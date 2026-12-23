import { execFileSync } from "node:child_process";

function claim(id) {
  try {
    execFileSync("__PYTHON__", ["-B", "__ROUTER__", "pi", id],
      { windowsHide: true, timeout: 3000, stdio: "ignore" });
  } catch { console.warn("Robot Chat could not select this Pi session"); }
}

export default function(pi) {
  pi.on("input", async (event, ctx) => {
    if (ctx.hasUI && event.source !== "extension" && !event.text?.startsWith("[Robot Chat"))
      claim(ctx.sessionManager.getSessionId());
  });
}
