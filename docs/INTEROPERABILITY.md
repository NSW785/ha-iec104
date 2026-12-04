# Interoperability (IEC 60870-5-104 clause 9)

This list follows the interoperability clause of IEC 60870-5-104 (and the
referenced clause 8 of IEC 60870-5-101) for **ha-iec104 v0.1.0** acting as
**controlled station** (slave/server). ■ = supported, □ = not supported.

## System or device

- □ System definition
- □ Controlling station definition (master)
- ■ Controlled station definition (slave)

## Application layer

### Frame and field lengths (fixed by IEC 60870-5-104)

| Field | Length |
|---|---|
| Common address of ASDU (CA) | 2 octets (1 … 65 534; 65 535 = global, accepted for C_IC, C_CS) |
| Information object address (IOA) | 3 octets (unstructured, 1 … 16 777 215) |
| Cause of transmission (COT) | 2 octets (originator address is mirrored in responses) |
| Maximum APDU length | 253 octets |

### Process information in monitor direction

| Type ID | Mnemonic | Supported | Used for |
|---|---|---|---|
| 1 | M_SP_NA_1 | ■ | interrogation, spontaneous, return information |
| 3 | M_DP_NA_1 | ■ | interrogation, spontaneous, return information |
| 9 | M_ME_NA_1 | ■ | interrogation, spontaneous, cyclic |
| 11 | M_ME_NB_1 | ■ | interrogation, spontaneous, cyclic |
| 13 | M_ME_NC_1 | ■ | interrogation, spontaneous, cyclic |
| 30 | M_SP_TB_1 | ■ | spontaneous / return information if `timestamp` is set |
| 31 | M_DP_TB_1 | ■ | spontaneous / return information if `timestamp` is set |
| 34 | M_ME_TD_1 | ■ | spontaneous if `timestamp` is set |
| 35 | M_ME_TE_1 | ■ | spontaneous if `timestamp` is set |
| 36 | M_ME_TF_1 | ■ | spontaneous if `timestamp` is set |
| 5, 7, 15, 20, 21, 32, 33, 37, 38–40 | step position, bitstring, integrated totals, packed, protection | □ | |

### Process information in control direction

| Type ID | Mnemonic | Supported |
|---|---|---|
| 45 | C_SC_NA_1 | ■ |
| 46 | C_DC_NA_1 | ■ |
| 47 | C_RC_NA_1 | ■ |
| 48 | C_SE_NA_1 | ■ |
| 49 | C_SE_NB_1 | ■ |
| 50 | C_SE_NC_1 | ■ |
| 51 | C_BO_NA_1 | □ |
| 58 | C_SC_TA_1 | ■ |
| 59 | C_DC_TA_1 | ■ |
| 60 | C_RC_TA_1 | ■ |
| 61 | C_SE_TA_1 | ■ |
| 62 | C_SE_TB_1 | ■ |
| 63 | C_SE_TC_1 | ■ |
| 64 | C_BO_TA_1 | □ |

A command is accepted with or without time tag regardless of the
configured type of the point; the point type selects NA/NB/NC.

### System information

| Type ID | Mnemonic | Direction | Supported |
|---|---|---|---|
| 70 | M_EI_NA_1 | monitor | ■ (configurable, after the first STARTDT of a connection) |
| 100 | C_IC_NA_1 | control | ■ station interrogation (QOI 20); group interrogation (QOI 21–36) is answered negatively |
| 101 | C_CI_NA_1 | control | □ |
| 102 | C_RD_NA_1 | control | □ |
| 103 | C_CS_NA_1 | control | ■ (time is not set; the deviation is shown as a diagnostic, optionally applied as offset to time tags) |
| 105 | C_RP_NA_1 | control | □ |
| 107 | C_TS_TA_1 | control | ■ |

Parameter types (110–113) and file transfer (120–127): □.

### Causes of transmission

| COT | Meaning | Sent |
|---|---|---|
| 1 | periodic, cyclic | ■ |
| 3 | spontaneous | ■ |
| 4 | initialized | ■ |
| 6 / 7 | activation / confirmation | ■ (7) |
| 8 / 9 | deactivation / confirmation | ■ (9, cancels a selected command) |
| 10 | activation termination | ■ |
| 11 | return information caused by a remote command | ■ |
| 20 | interrogated by station interrogation | ■ |
| 21–36 | interrogated by group | □ |
| 44 | unknown type identification | ■ |
| 45 | unknown cause of transmission | ■ |
| 46 | unknown common address of ASDU | ■ |
| 47 | unknown information object address | ■ |

Negative confirmations set the P/N bit. Commands with the test bit set are
never executed and are answered negatively.

### Basic application functions

- ■ Station initialization (end of initialization)
- ■ Cyclic data transmission (per point)
- □ Read procedure
- ■ Spontaneous transmission (with deadband for measured values)
- ■ Station interrogation; □ group interrogation
- ■ Clock synchronization (see C_CS above)
- ■ Command transmission: direct and select-before-operate (per point),
  select timeout configurable, short/long pulse and persistent
  qualifiers passed through or rejected (option)
- □ Transmission of integrated totals
- □ Parameter loading, parameter activation
- ■ Test procedure (C_TS_TA_1)
- □ File transfer
- □ Background scan
- □ Acquisition of transmission delay

## Link layer / TCP (clause 9.6)

| Parameter | Default | Range | Configurable |
|---|---|---|---|
| t0 (connection establishment) | 30 s | — | no (controlled station does not connect) |
| t1 (send or test APDU) | 15 s | 1 … 255 s | ■ |
| t2 (acknowledge, t2 < t1) | 10 s | 1 … 255 s | ■ |
| t3 (idle test frame) | 20 s | 1 … 172 800 s | ■ |
| k (max unacknowledged I-frames) | 12 | 1 … 32 767 | ■ |
| w (acknowledge after w I-frames) | 8 | 1 … 32 767, w ≤ 2/3 k recommended | ■ |
| Port | 2404 | any | ■ |

- ■ Redundant connections: several clients may connect; one connection per
  redundancy group is active (STARTDT). Number of connections and an IP
  whitelist are configurable. A connection that receives STARTDT replaces
  the active one.
- Events not acknowledged by the controlling station when a connection
  stops or drops are buffered and resent on the next active connection
  with their original time tag.
- □ TLS (IEC 62351-3).
