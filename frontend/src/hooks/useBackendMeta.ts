import { useEffect, useState } from "react";
import { fetchHealth, fetchMockScenarios } from "../api/client";
import type { BackendMeta } from "../types/ui";

/**
 * 拉取后端健康状态与 Mock 场景。
 *
 * 后端离线时保持 null，不抛错、不阻塞查询台的输入与提交。
 */
export function useBackendMeta(): BackendMeta {
  const [health, setHealth] = useState<BackendMeta["health"]>(null);
  const [scenarios, setScenarios] = useState<BackendMeta["scenarios"]>(null);

  useEffect(() => {
    let active = true;

    fetchHealth()
      .then((res) => {
        if (active) setHealth(res);
      })
      .catch(() => {
        /* 后端离线时页头显示「API 未连接」 */
      });

    fetchMockScenarios()
      .then((res) => {
        if (active) setScenarios(res.scenarios);
      })
      .catch(() => {
        /* 离线时不展示示例问题 */
      });

    return () => {
      active = false;
    };
  }, []);

  return { health, scenarios };
}
