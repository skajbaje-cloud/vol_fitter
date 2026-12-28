"""American or European, from LSEG's search on one option of the name."""
from __future__ import annotations

import pandas as pd
import pytest

from vol_fitter.db.models import NameRecord
from vol_fitter.snapshot.exercise_style import lookup_exercise_style


class Client:
    def __init__(self, reply):
        self.reply, self.asked = reply, None

    def search(self, **kw):
        self.asked = kw
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.mark.parametrize("reply, want", [
    (pd.DataFrame({"RIC": ["SPYx"], "ExerciseStyle": ["A"]}), "A"),
    (pd.DataFrame({"RIC": ["NDXx"], "ExerciseStyle": ["E"]}), "E"),
    (pd.DataFrame({"RIC": ["X"], "ExerciseStyle": [None]}), None),
    (pd.DataFrame(), None),
    (RuntimeError("no session"), None),
])
def test_lookup(reply, want):
    c = Client(reply)
    assert lookup_exercise_style(c, "SPYC192768000.U") == want
    assert c.asked["filter"] == "RIC eq 'SPYC192768000.U'"


def test_stored_apart_from_the_editable_settings(repo):
    name_id = repo.get_or_create_name_id(NameRecord(name="EXS.N", chain_ric="0#EXS*.U"))
    assert repo.get_name("EXS.N").exercise_style is None
    repo.set_exercise_style(name_id, "A")
    repo.update_name("EXS.N", display_name="Test")
    repo.get_or_create_name_id(NameRecord(name="EXS.N", chain_ric="0#EXS*.U"))      # re-registering keeps it
    assert repo.get_name("EXS.N").exercise_style == "A"
