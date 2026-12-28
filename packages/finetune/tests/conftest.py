"""Tests must never install packages from the network."""

import os

os.environ["CIRCUITFLOW_FINETUNE_NO_INSTALL"] = "1"
os.environ.setdefault("CIRCUITFLOW_STATE", "off")
