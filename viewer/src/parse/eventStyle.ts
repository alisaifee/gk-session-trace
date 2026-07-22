/** Event / tool color families for the web viewer. */

const TOOL_READ = new Set([
  "read_file",
  "grep",
  "list_dir",
  "web_search",
  "read_resource",
  "list_resources",
  "open_page",
  "open_page_with_find",
  "x_keyword_search",
  "x_semantic_search",
  "x_thread_fetch",
  "x_user_search",
]);

const TOOL_WRITE = new Set([
  "search_replace",
  "write_file",
  "create_file",
  "todo_write",
  "update_goal",
  "image_gen",
  "image_edit",
  "image_to_video",
  "reference_to_video",
]);

const TOOL_SHELL = new Set([
  "run_terminal_command",
  "get_command_or_subagent_output",
  "kill_command_or_subagent",
  "wait_commands_or_subagents",
  "monitor",
  "scheduler_create",
  "scheduler_delete",
  "scheduler_list",
]);

const TOOL_AGENT = new Set([
  "spawn_subagent",
  "ask_user_question",
  "enter_plan_mode",
  "exit_plan_mode",
  "use_tool",
  "search_tool",
  "call_mcp",
  "search_mcp",
]);

export type ToolFamily = "read" | "write" | "shell" | "agent" | "mcp" | "other";

export function toolFamily(name: string): ToolFamily {
  const n = (name || "").trim();
  if (!n) return "other";
  if (n.includes("__") || n.startsWith("mcp_")) return "mcp";
  if (TOOL_READ.has(n)) return "read";
  if (TOOL_WRITE.has(n)) return "write";
  if (TOOL_SHELL.has(n)) return "shell";
  if (TOOL_AGENT.has(n)) return "agent";
  const low = n.toLowerCase();
  if (/(read|get|list|search|grep|find)/.test(low)) return "read";
  if (/(write|edit|create|update|delete|save)/.test(low)) return "write";
  if (/(run|exec|shell|terminal|wait|kill)/.test(low)) return "shell";
  return "other";
}

export function formatToolDisplay(name: string): string {
  const n = (name || "").trim();
  if (!n) return "?";
  if (n.includes("__")) {
    const [server, method] = n.split("__", 2);
    if (server && method) return `${server} · ${method}`;
  }
  if (n.startsWith("mcp_") && n.length > 4) return `mcp · ${n.slice(4)}`;
  return n;
}

/** CSS class for event type (role palette). */
export function eventTypeClass(eventType: string, toolName = ""): string {
  const t = eventType || "";
  if (t === "user_message_chunk" || t === "user") return "ev-user";
  if (t === "agent_message_chunk" || t === "assistant") return "ev-agent";
  if (t === "agent_thought_chunk" || t === "thought") return "ev-thought";
  if (t === "plan") return "ev-plan";
  if (t === "tool_call") return `ev-tool-call fam-${toolFamily(toolName)}`;
  if (t === "tool_result" || t === "tool_call_update") return `ev-tool-result fam-${toolFamily(toolName)}`;
  if (
    t === "auto_compact_started" ||
    t === "auto_compact_completed" ||
    t === "compaction_checkpoint"
  ) {
    return "ev-session ev-compact";
  }
  if (
    [
      "turn_started",
      "turn_ended",
      "turn_completed",
      "task_backgrounded",
      "task_completed",
      "current_mode_update",
      "retry_state",
    ].includes(t)
  ) {
    return "ev-session";
  }
  if (["error", "session_error", "turn_error", "fatal_error"].includes(t)) return "ev-error";
  if (t === "system") return "ev-system";
  if (t.startsWith("subagent")) return "ev-subagent";
  return "ev-other";
}

export function typeLabel(eventType: string): string {
  return (eventType || "?").replace(/_/g, " ");
}

/**
 * Short, title-case labels for filters / badges (no tool name).
 * Prefer this over raw snake_case for UI chrome.
 */
export function friendlyTypeLabel(eventType: string): string {
  const t = eventType || "";
  switch (t) {
    case "user_message_chunk":
    case "user":
      return "User";
    case "agent_message_chunk":
    case "assistant":
      return "Agent";
    case "agent_thought_chunk":
    case "thought":
      return "Thought";
    case "tool_call":
      return "Tool call";
    case "tool_result":
    case "tool_call_update":
      return "Tool result";
    case "plan":
      return "Plan";
    case "turn_started":
      return "Turn start";
    case "turn_ended":
      return "Turn end";
    case "turn_completed":
      return "Turn done";
    case "auto_compact_started":
      return "Compact start";
    case "auto_compact_completed":
      return "Compact done";
    case "compaction_checkpoint":
      return "Checkpoint";
    case "task_backgrounded":
      return "Backgrounded";
    case "task_completed":
      return "Task done";
    case "subagent_spawned":
      return "Subagent start";
    case "subagent_finished":
      return "Subagent end";
    case "doom_loop_detected":
      return "Doom loop";
    case "current_mode_update":
      return "Mode";
    case "retry_state":
      return "Retry";
    case "available_commands_update":
      return "Commands";
    case "session_error":
    case "turn_error":
    case "fatal_error":
      return "Error";
    case "system":
      return "System";
    default:
      return typeLabel(t)
        .split(" ")
        .map((w) => (w ? w[0]!.toUpperCase() + w.slice(1) : w))
        .join(" ");
  }
}

/** Compact label for timeline row. */
export function shortTypeLabel(eventType: string, toolName = ""): string {
  const t = eventType || "";
  if (t === "user_message_chunk") return "user";
  if (t === "agent_message_chunk") return "agent";
  if (t === "agent_thought_chunk") return "thought";
  if (t === "tool_call") return toolName ? formatToolDisplay(toolName) : "tool call";
  if (t === "tool_result" || t === "tool_call_update") {
    return toolName ? `↳ ${formatToolDisplay(toolName)}` : "tool result";
  }
  if (t === "turn_started") return "turn started";
  if (t === "turn_ended") return "turn ended";
  if (t === "auto_compact_started") return "compact ▶";
  if (t === "auto_compact_completed") return "compact ■";
  if (t === "compaction_checkpoint") return "checkpoint";
  return typeLabel(t);
}

export function previewFor(eventType: string, content: string, rawInput: Record<string, unknown>): string {
  if (eventType === "tool_call" && rawInput && Object.keys(rawInput).length) {
    const keys = ["command", "target_file", "path", "pattern", "query", "prompt", "target_directory"];
    for (const k of keys) {
      if (rawInput[k] != null && String(rawInput[k]).trim()) {
        return `${k}=${String(rawInput[k]).replace(/\s+/g, " ").slice(0, 100)}`;
      }
    }
    return JSON.stringify(rawInput).replace(/\s+/g, " ").slice(0, 120);
  }
  return (content || "").replace(/\s+/g, " ").slice(0, 140);
}
