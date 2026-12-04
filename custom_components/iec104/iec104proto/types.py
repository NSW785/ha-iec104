"""Type IDs, causes of transmission and qualifiers (IEC 60870-5-101/-104)."""

from __future__ import annotations

import enum


class TypeID(enum.IntEnum):
    """Type identification (octet 1 of the ASDU); only the supported ones."""

    M_SP_NA_1 = 1
    M_DP_NA_1 = 3
    M_ME_NA_1 = 9
    M_ME_NB_1 = 11
    M_ME_NC_1 = 13
    M_SP_TB_1 = 30
    M_DP_TB_1 = 31
    M_ME_TD_1 = 34
    M_ME_TE_1 = 35
    M_ME_TF_1 = 36
    C_SC_NA_1 = 45
    C_DC_NA_1 = 46
    C_RC_NA_1 = 47
    C_SE_NA_1 = 48
    C_SE_NB_1 = 49
    C_SE_NC_1 = 50
    C_SC_TA_1 = 58
    C_DC_TA_1 = 59
    C_RC_TA_1 = 60
    C_SE_TA_1 = 61
    C_SE_TB_1 = 62
    C_SE_TC_1 = 63
    M_EI_NA_1 = 70
    C_IC_NA_1 = 100
    C_CS_NA_1 = 103
    C_TS_TA_1 = 107


# Monitoring type without time tag -> variant with CP56Time2a.
TIME_TAGGED: dict[TypeID, TypeID] = {
    TypeID.M_SP_NA_1: TypeID.M_SP_TB_1,
    TypeID.M_DP_NA_1: TypeID.M_DP_TB_1,
    TypeID.M_ME_NA_1: TypeID.M_ME_TD_1,
    TypeID.M_ME_NB_1: TypeID.M_ME_TE_1,
    TypeID.M_ME_NC_1: TypeID.M_ME_TF_1,
}
# Command type without time tag -> variant with CP56Time2a.
COMMAND_TIME_TAGGED: dict[TypeID, TypeID] = {
    TypeID.C_SC_NA_1: TypeID.C_SC_TA_1,
    TypeID.C_DC_NA_1: TypeID.C_DC_TA_1,
    TypeID.C_RC_NA_1: TypeID.C_RC_TA_1,
    TypeID.C_SE_NA_1: TypeID.C_SE_TA_1,
    TypeID.C_SE_NB_1: TypeID.C_SE_TB_1,
    TypeID.C_SE_NC_1: TypeID.C_SE_TC_1,
}
SETPOINT_TYPES = frozenset({TypeID.C_SE_NA_1, TypeID.C_SE_NB_1, TypeID.C_SE_NC_1})
MEASURED_TYPES = frozenset({TypeID.M_ME_NA_1, TypeID.M_ME_NB_1, TypeID.M_ME_NC_1})


class Cot(enum.IntEnum):
    """Cause of transmission (6 bits)."""

    PERIODIC = 1
    BACKGROUND = 2
    SPONTANEOUS = 3
    INITIALIZED = 4
    REQUEST = 5
    ACTIVATION = 6
    ACTIVATION_CON = 7
    DEACTIVATION = 8
    DEACTIVATION_CON = 9
    ACTIVATION_TERMINATION = 10
    RETURN_REMOTE = 11
    RETURN_LOCAL = 12
    INTERROGATED_STATION = 20
    UNKNOWN_TYPE = 44
    UNKNOWN_CAUSE = 45
    UNKNOWN_COMMON_ADDRESS = 46
    UNKNOWN_IOA = 47


class Quality(enum.IntFlag):
    """Quality descriptor bits (QDS; SIQ/DIQ use the same bits except OV)."""

    OV = 0x01  # overflow (measured values only)
    BL = 0x10  # blocked
    SB = 0x20  # substituted
    NT = 0x40  # not topical
    IV = 0x80  # invalid


GOOD = Quality(0)


class DoublePointValue(enum.IntEnum):
    """Double point information DPI."""

    INTERMEDIATE = 0
    OFF = 1
    ON = 2
    INDETERMINATE = 3


QOI_STATION = 20  # station interrogation (global)
COI_LOCAL_POWER_ON = 0
GLOBAL_COMMON_ADDRESS = 0xFFFF
