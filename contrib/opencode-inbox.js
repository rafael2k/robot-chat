import { Plugin } from "@opencode/plugin";
import { execFileSync } from "node:child_process";

export default Plugin.define({
  id: "robot-chat-inbox",
  async setup(ctx) {
    await ctx.session.hook("prompt", ({ sessionID, prompt }) => {
      if (prompt.text?.startsWith("[Robot Chat")) return;
      try {
        execFileSync("__PYTHON__", ["-B", "__ROUTER__", "opencode", sessionID],
          {windowsHide: true, timeout: 3000, stdio: "ignore"});
      } catch { console.warn("Robot Chat could not select this OpenCode session"); }
    });
  }
});
