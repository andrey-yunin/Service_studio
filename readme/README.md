# Service Studio Documentation Index

Дата baseline: 2026-07-01

## Current Docs

| File | Purpose |
|:-----|:--------|
| `../QUICK_START.md` | запуск, окружение, быстрые проверки |
| `../NEXT_SESSION_PROMPT.md` | файл быстрого входа для следующей сессии |
| `SERVICE_TOOL_SPECIFICATION.md` | назначение продукта и функциональные границы |
| `SERVICE_INFRASTRUCTURE_CONCEPT.md` | архитектура слоев и режимы Bench/Analyzer |
| `3_Application_Layer.md` | локальная памятка по DDS-240 transaction lifecycle |
| `IMPLEMENTATION_PLAN.md` | phased implementation plan |
| `WORK_REPORT.md` | отчет по текущему baseline |

## External Source of Truth

Не использовать локальные старые копии протокола как норматив.

```text
../../DDS-240_readme/DDS-240_eko_system/dds240_global_config.h
../../DDS-240_readme/DDS-240_eko_system/DDS-240_ECOSYSTEM_STANDARD.md
../../DDS-240_readme/DDS-240_eko_system/CAN_Protocol/3_Application_Layer.md
```

## Concept Summary

Service Studio - инженерный инструмент DDS-240.

Основные роли:

- CAN Adapter Workbench;
- CAN protocol workbench;
- service discovery/inventory;
- session CAN log with append-only auto-file history;
- `F001/F004/F007` health baseline;
- smoke-test runner;
- доменные плагины поверх общего transaction engine;
- Analyzer Mode через Conductor-owned safety/policy path.

## Important Rules

- **Начать с [обязательного правила эмуляции реальной DDS-240](SERVICE_INFRASTRUCTURE_CONCEPT.md#ecosystem-emulation-rule).**
  В системе управляет Дирижёр; эмулятор воспроизводит его поведение по
  контрактам и реальному коду. Команды — в Conductor Emulator, вкладки
  исполнителей — наблюдение и проверка результатов. Собственные политики
  Studio не вводятся; общие слои для всех исполнителей едины.
- `NodeID != DeviceType`.
- Inventory/status fields are protocol-derived; unknown fields stay
  placeholders, not local guesses.
- Executor bus uses Extended ID and strict `DLC=8`.
- `DONE` closes a transaction.
- `F007` is current mandatory health baseline.
- `F020/F021` is roadmap/read-only engineering diagnostics.
- Analyzer Mode must not bypass H723 for dangerous actions.
- UI must work through application APIs, not direct shell/CAN calls.
- Privileged adapter setup uses `pkexec` helper; Studio never sees a password.

## Legacy Files

The following files are kept only to avoid breaking old references:

| File | Status |
|:-----|:-------|
| `can_protocol.h` | documentation shim; not source of truth |
| `TEMP_SENSORS_EXECUTOR_REPORT.md` | legacy local copy; use ecosystem docs |
| `content` | legacy chat fragment replaced by pointer |
