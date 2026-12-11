"""What a host (Circuitry) embeds: the projection service.

detect(file) -> Flow + spans + layout; publishes the two contracts the
editor subscribes to: 1) the graph projection (nodes/edges), 2) status
events {nodeId, status, output}. The host's execution core is never
modified — it subscribes.
"""
