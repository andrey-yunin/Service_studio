/*
 * can_protocol.h
 *
 * Documentation shim for Service Studio.
 *
 * This file is intentionally not a local protocol authority. The previous copy
 * contained stale DeviceType values and old magic keys. Service Studio code and
 * documentation must use the DDS-240 ecosystem reference instead:
 *
 *   ../../DDS-240_readme/DDS-240_eko_system/dds240_global_config.h
 *
 * Current baseline reminders:
 * - Executor CAN bitrate: 1 Mbit/s.
 * - Executor frames: 29-bit Extended ID, strict DLC=8.
 * - NodeID Thermo is 0x40, but DeviceType Thermo is 0x02.
 * - REBOOT magic is 0x55AA.
 * - FACTORY_RESET magic is 0xDEAD.
 */

#ifndef SERVICE_STUDIO_README_CAN_PROTOCOL_H_
#define SERVICE_STUDIO_README_CAN_PROTOCOL_H_

#include "../../DDS-240_readme/DDS-240_eko_system/dds240_global_config.h"

#endif /* SERVICE_STUDIO_README_CAN_PROTOCOL_H_ */
