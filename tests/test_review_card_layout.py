"""Retain the phone-width layout contract independently of review bindings."""

from kinocut.review_card import render_review_card


def test_card_stacks_for_phone_width():
    html = render_review_card(title="cut.mp4", facts={"Duration": "0:42"}, images=[], actions=[("Inspect", "details")])
    phone = html.split("@media (max-width:480px){", 1)[1].split("\n}", 1)[0]
    assert "dl{grid-template-columns:1fr" in phone
    assert ".actions{flex-direction:column}" in phone
    assert "min-height:44px" in phone
    assert "overflow-wrap:anywhere" in html
