import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from lxml import etree


HERE = Path(__file__).resolve().parent


class XmltvTest(unittest.TestCase):
    def test_programme_order(self):
        channel = dict(pk="1", canonical_name="one", name="One", ordernum=1,
                       logo="https://example.org/logo.png", language="de")
        # The API can put language before title, and country before date.
        programme = {
            "timeslot": {"lower": "2099-01-01T12:00:00Z", "upper": "2099-01-01T13:00:00Z"},
            "channel": channel,
            "title": "First",
            "sub_title": "Pilot",
            "desc": "Description",
            "categories": ["Comedy", "Drama"],
            "country": "CH",
            "date": 2024,
            "icons": ["https://example.org/show.png"],
        }
        other = dict(reversed(list(programme.items())))
        other.update(
            title="Second", star_rating="4/5", rating="PG", rating_system="MPAA",
            subtitles="en", premiere=True, episode_num="1", episode_num_system="onscreen",
            credits=[
                {"position": "actor", "name": "A"},
                {"position": "director", "name": "B"},
                {"position": "actor", "name": "C"},
            ],
        )

        # Run the CLI with fresh cached data, without contacting TV7.
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "tmp"
            cache.mkdir()
            (cache / "fiber7-tv-channels.v2.json").write_text(json.dumps({"results": [channel]}))
            (cache / "getEPG-1.json").write_text(json.dumps({"results": [programme, other]}))
            output = subprocess.check_output(
                [sys.executable, HERE / "tv7-epg-parser.py"], cwd=directory)

        tv = etree.fromstring(output)
        etree.DTD(str(HERE / "xmltv.dtd")).assertValid(tv)
        first, second = tv.findall("programme")
        for item in (first, second):
            self.assertEqual(item.findtext("language"), "de")
            self.assertEqual(item.findtext("date"), "2024")
            self.assertEqual(item.findtext("country"), "CH")
            self.assertEqual(item.find("icon").get("src"), programme["icons"][0])
            self.assertEqual(item.xpath("category/text()"), ["Comedy", "Drama"])
        self.assertEqual(second.xpath("credits/actor/text()"), ["A", "C"])
        self.assertEqual(second.findtext("subtitles/language"), "en")
        self.assertEqual(second.findtext("rating[@system='MPAA']/value"), "PG")
        self.assertEqual(second.findtext("star-rating/value"), "4/5")
