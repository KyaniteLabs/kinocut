"""Pre-V3 measured archive/hash controls and unchanged world contracts."""

import pytest

from kinocut_sound.public.mix_request import load_mix_request
from tests.test_sound_public_mix import mix_project, _render  # noqa: F401
from tests.test_sound_static_routing import routed_project, make_stereo


@pytest.mark.parametrize(
    "version,stereo,request_hash,archive_hash",
    [
        (
            1,
            False,
            "2d374968efa06411fd9b993ebd47da07c0475fcd867d308d2db6ae84b662c536",
            "47ccb879a5bbda14a80c356503940aba73e6d1285a02af93e69b6095a83790c4",
        ),
        (
            2,
            True,
            "9eee84918799f3fa2d540a75a731b9293fc30cb4213fee87cdad20e6f142d978",
            "9974e6bab51ad51d5c0255d64e5fcd90d3905cab63390443c81eaa4391f48cb4",
        ),
    ],
)
def test_measured_v1_v2_archive_identity(mix_project, version, stereo, request_hash, archive_hash):  # noqa: F811
    pair = routed_project.__wrapped__(mix_project) if version == 2 else mix_project
    root, request = pair
    if stereo:
        if version == 1:
            request["plan"]["routing"] = {"tracks": []}
        make_stereo(root, request)
    assert load_mix_request(request).canonical_id() == "sha256:" + request_hash
    assert _render(root, request)["output_sha256"] == "sha256:" + archive_hash
