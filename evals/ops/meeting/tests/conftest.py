# -*- coding: utf-8 -*-
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MEETING = os.path.dirname(HERE)          # evals/ops/meeting
TOOLS = os.path.join(MEETING, "tools")

for p in (MEETING, TOOLS):
    if p not in sys.path:
        sys.path.insert(0, p)
