import { invoke } from "@tauri-apps/api/core";

/**
 * 统一的引擎命令通道。
 * sidecar 进程死亡（崩溃 / 被更新替换 / 手动结束）后，Rust 侧管道会报
 * "Write error" / "Engine process died" / "not initialized"。
 * 这里捕获此类错误 → start_engine（Rust 侧已支持死进程自动清理重启）→ 重试一次。
 * 业务错误（status:"error"）不在此层处理，照常返回给调用方。
 */
export async function engineInvoke(cmdJson: string): Promise<string> {
  try {
    return await invoke("send_command_to_engine", { cmdJson });
  } catch (e) {
    const msg = String(e);
    const pipeDead =
      msg.includes("Write error") ||
      msg.includes("Engine process died") ||
      msg.includes("not initialized");
    if (!pipeDead) throw e;
    await invoke("start_engine");
    return await invoke("send_command_to_engine", { cmdJson });
  }
}
