"""Tests must never install packages from the network."""

import os

os.environ["COGERRA_FINETUNE_NO_INSTALL"] = "1"
os.environ.setdefault("COGERRA_STATE", "off")
