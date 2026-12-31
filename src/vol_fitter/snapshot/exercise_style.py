"""Are a name's options American or European? Asked of LSEG once per name, on one of its own options."""
from __future__ import annotations

from vol_fitter.logging_setup import get_logger

logger = get_logger(__name__)

AMERICAN, EUROPEAN = "A", "E"


def lookup_exercise_style(client, option_ric: str) -> str | None:
    """'A', 'E', or None when LSEG doesn't say. Never raises: it runs beside a snap, which must not fail over it."""
    try:
        df = client.search(filter=f"RIC eq '{option_ric}'", select="RIC,ExerciseStyle", top=1)
        style = str(df["ExerciseStyle"].iloc[0]).strip().upper()[:1] if len(df) and "ExerciseStyle" in df else ""
    except Exception as exc:
        logger.warning("exercise style of %s not read: %s", option_ric, exc)
        return None
    if style not in (AMERICAN, EUROPEAN):
        logger.warning("LSEG gave no exercise style for %s", option_ric)
        return None
    return style
