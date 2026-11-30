import { spawn } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";

export default {
  id: "clusterfork.notify",
  setup(ctx) {
    const controller = new AbortController();
    const notifier = join(homedir(), ".config/clusterfork/bin/clusterfork-notify");
    const types = ["session.execution.succeeded"];
    void (async () => {
      for await (const event of ctx.event.subscribe({ types, signal: controller.signal })) {
        if (controller.signal.aborted) break;
        if (event.type !== types[0]) continue;
        try {
          const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(2500)]);
          const session = await ctx.session.get({ sessionID: event.data.sessionID }, { signal });
          if (signal.aborted || session.parentID || session.time.archived) continue;
          if (session.location.directory !== ctx.location.directory) continue;
          const child = spawn("timeout", ["--kill-after=1s", "12s", notifier, "opencode"], {
            cwd: session.location.directory,
            stdio: "ignore",
          });
          child.once("error", () => {});
          child.unref();
        } catch {
          // A missing session or workspace cannot produce a completion alert.
        }
      }
    })().catch(() => {});
    return () => controller.abort();
  },
};
