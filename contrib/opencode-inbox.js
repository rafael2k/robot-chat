import { Plugin } from "@opencode/plugin";
import { execFile } from "node:child_process";

export default Plugin.define({
  id: "robot-chat-inbox",
  async setup(ctx) {
    await ctx.session.hook("prompt", ({ sessionID, prompt }) => {
      if (prompt.text?.startsWith("[Robot Chat")) return;
      // Do not block: the router asks this same service for the session's directory.
      execFile("__PYTHON__", ["-B", "__ROUTER__", "opencode", sessionID],
        {windowsHide: true, timeout: 15000}, (error) => {
          if (error) console.warn("Robot Chat could not select this OpenCode session");
        });
    });
  }
});
