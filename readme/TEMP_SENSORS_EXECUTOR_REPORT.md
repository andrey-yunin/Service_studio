# Legacy Thermo Executor Report Note

Дата обновления: 2026-06-30

Этот файл больше не является актуальным отчетом по Thermo Executor. Он оставлен
только как совместимость со старыми ссылками внутри раннего `service_studio`
прототипа.

Актуальный статус Thermo/Sensor Executor и общий DDS-240 baseline читать здесь:

```text
../../DDS-240_readme/DDS-240_eko_system/DDS-240_ECOSYSTEM_STANDARD.md
../../DDS-240_readme/DDS-240_eko_system/dds240_global_config.h
../../DDS-240_readme/DDS-240_eko_system/Thermo/TEMP_SENSORS_EXECUTOR_REPORT.md
```

Ключевые актуальные значения:

```text
NodeID Thermo:     0x40
DeviceType Thermo: 0x02
CAN:               1 Mbit/s, 29-bit Extended ID, strict DLC=8
Service baseline:  F001, F004, F007 -> ACK -> DATA... -> DONE
Thermo service:    F101, F102, F103/F105, F104
```

Для Service Studio этот файл не должен использоваться как источник констант или
контрактов.
