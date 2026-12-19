# apps/api（占位）

业务 API。Phase 1 未实现，仅占位目录。

规划：FastAPI，端口 8000，只绑 127.0.0.1。
统一入口：/agent-runs，输入 enterprise_id / project_id / input_refs /
semantic_version / gate，输出 draft 版本、证据引用、授权状态、待确认人、
黄红牌、成本、trace_id。