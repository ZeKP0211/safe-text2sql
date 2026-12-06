import { useCallback, useEffect, useState } from "react";
import { fetchHealth, fetchMockScenarios } from "../api/client";
import type { BackendMetaState } from "../types/ui";

/**
 * 拉取后端健康状态与 Mock 场景。
 *
 * 后端离线时保持 null，不抛错、不阻塞查询台的输入与提交；`refresh` 用于「后端比页面晚启动」
 * 的场景，用户点一下就能重新探测，不必刷新整页。
 */
export function useBackendMeta(): BackendMetaState {
  const [health, setHealth] = useState<BackendMetaState["health"]>(null);
  const [scenarios, setScenarios] = useState<BackendMetaState["scenarios"]>(null);
  const [checking, setChecking] = useState(true);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    let active = true;
    setChecking(true);

    void Promise.allSettled([fetchHealth(), fetchMockScenarios()]).then(([healthResult, scenarioResult]) => {
      if (!active) return;
      setHealth(healthResult.status === "fulfilled" ? healthResult.value : null);
      setScenarios(scenarioResult.status === "fulfilled" ? scenarioResult.value.scenarios : null);
      setChecking(false);
    });

    return () => {
      active = false;
    };
  }, [nonce]);

  const refresh = useCallback(() => setNonce((value) => value + 1), []);

  return { health, scenarios, checking, refresh };
}
