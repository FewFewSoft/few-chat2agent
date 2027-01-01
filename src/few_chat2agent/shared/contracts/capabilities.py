"""Native operations at the fixed engine boundary."""

from enum import StrEnum


class Capability(StrEnum):
    SESSION = "session"
    QUOTA = "quota"
    MODEL_CATALOG = "model_catalog"
    EXECUTION_METADATA = "execution_metadata"
