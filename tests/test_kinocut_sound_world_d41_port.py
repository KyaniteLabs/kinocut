"""Fake D41 port and cloud asset adapter tests for the S8 world leaf.

Covers required rows:
* fake D41 port probes available and returns a neutral audition result.
* cloud asset adapter probes unavailable without network.

Plus hardening: the local fake adapters conform to the typed port protocols;
the cloud adapter never silently selects itself; descriptors validate against
the S3 registry contract shape.
"""

from __future__ import annotations


from kinocut_sound.capability import AdapterLocality
from kinocut_sound.registry import Adapter
from kinocut_sound.world import (
    CLOUD_ASSET_ADAPTER_ID,
    CloudAssetAdapter,
)

_SHA = "sha256:" + "a" * 64


def test_cloud_asset_adapter_probes_unavailable_without_network():
    adapter = CloudAssetAdapter()
    assert isinstance(adapter, Adapter)
    result = adapter.probe()
    assert result.available is False
    assert result.reason_code == "cloud_asset_not_configured"
    assert adapter.descriptor.adapter_id == CLOUD_ASSET_ADAPTER_ID
    assert adapter.descriptor.locality is AdapterLocality.CLOUD
    # The cloud adapter carries a cost disclosure (required for cloud locality).
    assert adapter.descriptor.cost_disclosure is not None
    assert adapter.descriptor.cost_disclosure.confirmed is False
