/** Host-wide signal to close MCP App fullscreen overlays (e.g. vault note reader). */

export const MCP_APP_DISMISS_FULLSCREEN_EVENT = "mcp-app-dismiss-fullscreen";

/** Collapse every open MCP App fullscreen frame back to inline (task chat visible). */
export function dismissMcpAppFullscreen(): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent(MCP_APP_DISMISS_FULLSCREEN_EVENT));
}
