/** Build a session timeline from updates.jsonl / chat / events. */
import type { ParsedTrace, SessionMeta, TraceEvent } from "./types";
import { extractArchive, membersToMap, textFromBytes } from "./tar";

const MESSAGE_TYPE_MAP: Record<string, string> = {
  user_message_chunk: "user_message_chunk",
  agent_message_chunk: "agent_message_chunk",
  agent_thought_chunk: "agent_thought_chunk",
};

export function parseTraceBundle(bytes: Uint8Array): ParsedTrace {
  let members = extractArchive(bytes);
  let files = membersToMap(members);

  // If the export wraps an inner grok-trace.tar.gz, unwrap and use that.
  const nestedKey = [...files.keys()].find(
    (k) => k === "grok-trace.tar.gz" || k.endsWith("/grok-trace.tar.gz"),
  );
  if (nestedKey) {
    const nested = extractArchive(files.get(nestedKey)!);
    const nestedMap = membersToMap(nested);
    const merged = new Map<string, Uint8Array>();
    for (const [k, v] of files) merged.set(`outer/${k}`, v);
    for (const [k, v] of nestedMap) merged.set(k, v);
    files = merged;
    members = [...merged.entries()].map(([name, data]) => ({ name, data }));
  }

  const sessionRoot = findSessionRoot(files);

  const sessionFiles = filterSessionFiles(files, sessionRoot);
  const summary = readJson(sessionFiles.get("summary.json"));
  const signals = readJson(sessionFiles.get("signals.json"));

  const sessionId =
    str(summary?.info?.id) ||
    str(summary?.session_id) ||
    str(summary?.id) ||
    sessionRoot?.split("/").filter(Boolean).pop() ||
    "session";

  let timeline: TraceEvent[] = [];
  let source: SessionMeta["source"] = "empty";

  if (sessionFiles.has("updates.jsonl")) {
    timeline = parseUpdatesJsonl(textFromBytes(sessionFiles.get("updates.jsonl")!));
    source = "updates";
  } else if (sessionFiles.has("chat_history.jsonl")) {
    timeline = parseChatHistory(textFromBytes(sessionFiles.get("chat_history.jsonl")!));
    source = "chat";
  }

  const markers = sessionFiles.has("events.jsonl")
    ? parseRuntimeMarkers(textFromBytes(sessionFiles.get("events.jsonl")!))
    : { events: [] as TraceEvent[], turnOutcome: "" };

  if (markers.events.length) {
    timeline = mergeByTimestamp(timeline, markers.events);
  }
  if (!timeline.length && markers.events.length) {
    timeline = markers.events;
    source = "events";
  }

  // reindex
  timeline = timeline.map((e, i) => ({ ...e, index: i }));

  const toolCalls = timeline.filter((e) => e.eventType === "tool_call");
  const toolFails = timeline.filter(
    (e) => e.eventType === "tool_result" && e.isError,
  ).length;
  const errors = timeline.filter((e) => e.isError).length;

  const createdAt = str(summary?.created_at) || "";
  const updatedAt = str(summary?.updated_at) || "";
  const durationSeconds = durationBetween(createdAt, updatedAt);

  const meta: SessionMeta = {
    sessionId,
    title:
      str(summary?.generated_title) ||
      str(summary?.title) ||
      str(summary?.session_summary)?.slice(0, 80) ||
      sessionId,
    summaryText: str(summary?.session_summary) || str(summary?.summary) || "",
    modelId:
      str(summary?.current_model_id) ||
      str(summary?.model_id) ||
      str(summary?.info?.model_id) ||
      "unknown",
    createdAt,
    updatedAt,
    numMessages: num(summary?.num_messages) || timeline.filter((e) => e.eventType.includes("message")).length,
    durationSeconds,
    toolCallCount: toolCalls.length,
    toolFailureCount: toolFails,
    errorCount: errors,
    turnOutcome: markers.turnOutcome || "",
    source,
    memberPaths: [...files.keys()].sort(),
  };

  // context usage from signals if present
  void signals;

  return { meta, timeline, files };
}

function findSessionRoot(files: Map<string, Uint8Array>): string | null {
  // Prefer path containing updates.jsonl or summary.json
  const candidates = new Set<string>();
  for (const key of files.keys()) {
    const base = key.split("/").pop() || "";
    if (["updates.jsonl", "summary.json", "events.jsonl", "chat_history.jsonl"].includes(base)) {
      const parts = key.split("/");
      parts.pop();
      candidates.add(parts.join("/"));
    }
  }
  if (!candidates.size) return null;
  // Prefer deepest non-outer path
  const sorted = [...candidates].filter((c) => !c.startsWith("outer")).sort((a, b) => b.length - a.length);
  return (sorted[0] ?? [...candidates][0]) ?? "";
}

function filterSessionFiles(
  files: Map<string, Uint8Array>,
  root: string | null,
): Map<string, Uint8Array> {
  const out = new Map<string, Uint8Array>();
  const prefix = root ? (root.endsWith("/") ? root : root + "/") : "";
  for (const [k, v] of files) {
    if (root === null) continue;
    if (root === "") {
      if (!k.includes("/")) out.set(k, v);
      continue;
    }
    if (k.startsWith(prefix)) {
      out.set(k.slice(prefix.length), v);
    } else if (k === root) {
      // n/a
    }
  }
  // also accept flat if empty
  if (!out.size) {
    for (const [k, v] of files) {
      const base = k.split("/").pop()!;
      if (["updates.jsonl", "summary.json", "events.jsonl", "chat_history.jsonl", "signals.json"].includes(base)) {
        out.set(base, v);
      }
    }
  }
  return out;
}

function parseUpdatesJsonl(text: string): TraceEvent[] {
  const events: TraceEvent[] = [];
  const pending = new Map<string, TraceEvent>();
  const resultByCall = new Map<string, number>();
  let idx = 0;
  let lineNo = 0;

  for (const line of text.split("\n")) {
    lineNo++;
    if (!line.trim()) continue;
    // skip intermediate streaming tool updates
    if (line.includes("tool_call_update") && !/(completed|failed|isError)/.test(line)) {
      continue;
    }
    let raw: any;
    try {
      raw = JSON.parse(line);
    } catch {
      continue;
    }
    const update = raw?.params?.update ?? raw?.update ?? {};
    const etype = String(update.sessionUpdate || "");
    const ts = asEpoch(raw.timestamp ?? raw.ts);

    if (etype in MESSAGE_TYPE_MAP) {
      const content = extractMessageText(update.content);
      const mapped = MESSAGE_TYPE_MAP[etype]!;
      const last = events[events.length - 1];
      if (last && last.eventType === mapped && mapped !== "user_message_chunk") {
        last.content += content;
      } else {
        events.push({
          index: idx++,
          eventType: mapped,
          timestamp: ts,
          content,
          toolName: "",
          toolCallId: "",
          rawInput: {},
          isError: false,
          updateIndex: lineNo,
        });
      }
    } else if (etype === "tool_call") {
      const callId = String(update.toolCallId || "");
      const rawInput =
        update.rawInput && typeof update.rawInput === "object" ? update.rawInput : {};
      const toolName = resolveToolName(String(update.title || "unknown"), rawInput);
      const ev: TraceEvent = {
        index: idx++,
        eventType: "tool_call",
        timestamp: ts,
        content: "",
        toolName,
        toolCallId: callId,
        rawInput,
        isError: false,
        updateIndex: lineNo,
      };
      events.push(ev);
      pending.set(callId, ev);
    } else if (etype === "tool_call_update") {
      const callId = String(update.toolCallId || "");
      const status = String(update.status || "").toLowerCase();
      const isError =
        Boolean(update.isError) || status === "failed" || status === "error";
      let content = extractToolResultContent(update.content ?? update);
      if (content.length > 200_000) content = content.slice(0, 200_000) + "\n…[truncated]";

      const existingIdx = resultByCall.get(callId);
      if (existingIdx != null && events[existingIdx]) {
        events[existingIdx]!.content = content;
        events[existingIdx]!.isError = isError;
        events[existingIdx]!.timestamp = ts ?? events[existingIdx]!.timestamp;
      } else {
        const ev: TraceEvent = {
          index: idx++,
          eventType: "tool_result",
          timestamp: ts,
          content,
          toolName: pending.get(callId)?.toolName || String(update.title || ""),
          toolCallId: callId,
          rawInput: {},
          isError,
          updateIndex: lineNo,
        };
        resultByCall.set(callId, events.length);
        events.push(ev);
      }
    } else if (etype === "plan") {
      events.push({
        index: idx++,
        eventType: "plan",
        timestamp: ts,
        content: JSON.stringify(update.todos ?? update, null, 2).slice(0, 2000),
        toolName: "",
        toolCallId: "",
        rawInput: {},
        isError: false,
        updateIndex: lineNo,
      });
    } else if (etype) {
      // keep other session updates lightly (incl. compaction checkpoints)
      if (
        [
          "task_backgrounded",
          "task_completed",
          "turn_completed",
          "subagent_spawned",
          "subagent_finished",
          "available_commands_update",
          "auto_compact_started",
          "auto_compact_completed",
          "compaction_checkpoint",
          "doom_loop_detected",
          "current_mode_update",
          "retry_state",
        ].includes(etype)
      ) {
        const content =
          etype.startsWith("auto_compact") || etype === "compaction_checkpoint"
            ? formatCompactionUpdate(etype, update)
            : JSON.stringify(update).slice(0, 500);
        events.push({
          index: idx++,
          eventType: etype,
          timestamp: ts,
          content,
          toolName: "",
          toolCallId: String(update.tool_call_id || update.toolCallId || update.checkpointId || ""),
          rawInput: typeof update === "object" && update ? (update as Record<string, unknown>) : {},
          isError: etype === "doom_loop_detected",
          updateIndex: lineNo,
        });
      }
    }
  }
  return events;
}

/** Short human preview for compaction sessionUpdate rows. */
function formatCompactionUpdate(etype: string, update: Record<string, unknown>): string {
  const bits: string[] = [];
  const pi =
    update.promptIndex ??
    update.prompt_index ??
    update.promptIndexAtCompaction ??
    update.prompt_index_at_compaction;
  if (pi != null && String(pi).trim() !== "") bits.push(`prompt_index=${pi}`);
  const cid = update.checkpointId ?? update.checkpoint_id ?? update.id;
  if (cid != null && String(cid).trim() !== "") {
    const s = String(cid);
    bits.push(`checkpoint=${s.length > 12 ? s.slice(0, 8) + "…" : s}`);
  }
  for (const k of ["reason", "trigger", "status", "tokensBefore", "tokensAfter", "message"]) {
    const v = update[k];
    if (v != null && String(v).trim() !== "") bits.push(`${k}=${String(v).slice(0, 80)}`);
  }
  if (!bits.length) {
    try {
      return JSON.stringify(update).slice(0, 400);
    } catch {
      return etype;
    }
  }
  return bits.join("  ");
}

function parseChatHistory(text: string): TraceEvent[] {
  const events: TraceEvent[] = [];
  let idx = 0;
  let lineNo = 0;
  for (const line of text.split("\n")) {
    lineNo++;
    if (!line.trim()) continue;
    let raw: any;
    try {
      raw = JSON.parse(line);
    } catch {
      continue;
    }
    const role = String(raw.role || raw.type || "").toLowerCase();
    const content = extractMessageText(raw.content ?? raw.text ?? raw.message ?? "");
    if (!content && !role) continue;
    let eventType = "agent_message_chunk";
    if (role === "user" || role === "human") eventType = "user_message_chunk";
    else if (role === "system") eventType = "system";
    else if (role === "tool" || role === "function") eventType = "tool_result";
    events.push({
      index: idx++,
      eventType,
      timestamp: asEpoch(raw.timestamp ?? raw.ts ?? raw.created_at),
      content,
      toolName: String(raw.name || raw.tool_name || ""),
      toolCallId: String(raw.tool_call_id || raw.id || ""),
      rawInput: typeof raw === "object" ? raw : {},
      isError: Boolean(raw.is_error || raw.isError),
      updateIndex: lineNo,
    });
  }
  return events;
}

function parseRuntimeMarkers(text: string): { events: TraceEvent[]; turnOutcome: string } {
  const events: TraceEvent[] = [];
  let turnOutcome = "";
  let idx = 0;
  let lineNo = 0;
  for (const line of text.split("\n")) {
    lineNo++;
    if (!line.trim()) continue;
    let ev: any;
    try {
      ev = JSON.parse(line);
    } catch {
      continue;
    }
    const et = String(ev.type || "");
    const ts = asEpoch(ev.ts ?? ev.timestamp);
    if (et === "turn_started") {
      const parts = ["turn started"];
      if (ev.turn_number != null) parts.push(`turn_number=${ev.turn_number}`);
      if (ev.model_id) parts.push(`model=${ev.model_id}`);
      events.push({
        index: idx++,
        eventType: "turn_started",
        timestamp: ts,
        content: parts.join("  "),
        toolName: "",
        toolCallId: "",
        rawInput: {},
        isError: false,
        updateIndex: lineNo,
      });
    } else if (et === "turn_ended") {
      const outcome = String(ev.outcome || ev.status || "unknown");
      turnOutcome = outcome;
      const ok = ["success", "ok", "completed", "complete", ""].includes(outcome.toLowerCase());
      events.push({
        index: idx++,
        eventType: "turn_ended",
        timestamp: ts,
        content: `turn ended  outcome=${outcome}`,
        toolName: "",
        toolCallId: "",
        rawInput: {},
        isError: !ok,
        updateIndex: lineNo,
      });
    } else if (["error", "session_error", "turn_error", "fatal_error"].includes(et)) {
      turnOutcome = turnOutcome || "error";
      events.push({
        index: idx++,
        eventType: et,
        timestamp: ts,
        content: String(ev.message || ev.error || ev.detail || JSON.stringify(ev).slice(0, 200)),
        toolName: "",
        toolCallId: "",
        rawInput: {},
        isError: true,
        updateIndex: lineNo,
      });
    }
  }
  return { events, turnOutcome };
}

function mergeByTimestamp(a: TraceEvent[], b: TraceEvent[]): TraceEvent[] {
  const all = [...a, ...b];
  all.sort((x, y) => {
    const tx = x.timestamp ?? 0;
    const ty = y.timestamp ?? 0;
    if (tx !== ty) return tx - ty;
    return x.updateIndex - y.updateIndex;
  });
  return all;
}

function extractMessageText(content: unknown): string {
  if (content == null) return "";
  if (typeof content === "string") return content;
  if (typeof content === "object") {
    const c = content as any;
    if (typeof c.text === "string") return c.text;
    if (Array.isArray(c)) {
      return c.map((p) => extractMessageText(p)).join("");
    }
    if (c.type === "text" && typeof c.text === "string") return c.text;
    if (typeof c.content === "string") return c.content;
  }
  return String(content);
}

function extractToolResultContent(content: unknown): string {
  if (content == null) return "";
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .map((p) => {
        if (typeof p === "string") return p;
        if (p && typeof p === "object") {
          const o = p as any;
          if (typeof o.text === "string") return o.text;
          if (typeof o.content === "string") return o.content;
          return JSON.stringify(o);
        }
        return String(p);
      })
      .join("\n");
  }
  if (typeof content === "object") {
    const o = content as any;
    if (typeof o.text === "string") return o.text;
    if (o.content != null) return extractToolResultContent(o.content);
    return JSON.stringify(content, null, 2);
  }
  return String(content);
}

function resolveToolName(title: string, rawInput: Record<string, unknown>): string {
  const t = (title || "").trim() || "unknown";
  const key = t.toLowerCase().replace(/-/g, "_");
  if (["use_tool", "call_mcp", "call_mcp_tool", "mcp_tool"].includes(key)) {
    const nested = String(rawInput.tool_name || rawInput.name || "").trim();
    if (nested) return nested;
  }
  const human: Record<string, string> = { "web search": "web_search" };
  return human[t.toLowerCase().replace(/:$/, "")] || t;
}

function asEpoch(v: unknown): number | null {
  if (v == null) return null;
  if (typeof v === "number") {
    return v > 1e12 ? Math.floor(v / 1000) : Math.floor(v);
  }
  if (typeof v === "string") {
    const n = Number(v);
    if (Number.isFinite(n) && v.trim() !== "") {
      return n > 1e12 ? Math.floor(n / 1000) : Math.floor(n);
    }
    const t = Date.parse(v);
    return Number.isFinite(t) ? Math.floor(t / 1000) : null;
  }
  return null;
}

function readJson(data: Uint8Array | undefined): any {
  if (!data) return null;
  try {
    return JSON.parse(textFromBytes(data));
  } catch {
    return null;
  }
}

function str(v: unknown): string {
  if (v == null) return "";
  return String(v);
}

function num(v: unknown): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : 0;
}

function durationBetween(a: string, b: string): number {
  const ta = Date.parse(a);
  const tb = Date.parse(b);
  if (!Number.isFinite(ta) || !Number.isFinite(tb) || tb < ta) return 0;
  return (tb - ta) / 1000;
}
