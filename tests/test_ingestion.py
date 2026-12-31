"""Tests for policy ingestion edge cases."""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch


class TestPortableManifest(unittest.TestCase):
    def test_source_id_depends_on_content_not_absolute_path(self) -> None:
        from src.regbot.ingestion import _stable_source_id

        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            first_path = os.path.join(first, "policy.txt")
            second_path = os.path.join(second, "policy.txt")
            for path in (first_path, second_path):
                with open(path, "w", encoding="utf-8") as f:
                    f.write("The same authoritative policy text.")
            self.assertEqual(_stable_source_id(first_path), _stable_source_id(second_path))

            with open(second_path, "w", encoding="utf-8") as f:
                f.write("A revised authoritative policy text.")
            self.assertNotEqual(_stable_source_id(first_path), _stable_source_id(second_path))

    def test_temporary_copy_gets_the_source_id_of_its_original_name(self) -> None:
        from src.regbot.ingestion import _stable_source_id

        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            temporary_copy = os.path.join(first, "tmpab12cd34.txt")
            original = os.path.join(second, "policy.txt")
            for path in (temporary_copy, original):
                with open(path, "w", encoding="utf-8") as f:
                    f.write("The same authoritative policy text.")
            self.assertEqual(
                _stable_source_id(temporary_copy, "policy.txt"), _stable_source_id(original)
            )

    def test_write_manifest_strips_legacy_source_path(self) -> None:
        from src.regbot.ingestion import read_manifest, write_manifest

        chunks = [
            {
                "id": "policy_c0",
                "text": "Policy text",
                "metadata": {"source": "policy.txt", "source_path": "/private/policy.txt"},
            }
        ]
        with tempfile.TemporaryDirectory() as store:
            write_manifest(store, chunks)
            metadata = read_manifest(store)[0]["metadata"]
        self.assertNotIn("source_path", metadata)


class TestUploadedSourceName(unittest.TestCase):
    """UI uploads are ingested from a temporary copy; chunks must name the uploaded file."""

    POLICY = (
        "Researchers must obtain consent before sharing genomic data with international "
        "collaborators, and must honour any later withdrawal request."
    )

    def _ingest_temporary_copy(self, source_name: str | None) -> list[dict]:
        from src.regbot.ingestion import ingest_policy_file, read_manifest

        model = Mock()
        model.encode.return_value.tolist.return_value = [[0.0]]
        with tempfile.TemporaryDirectory() as store:
            path = os.path.join(store, "tmpab12cd34.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.POLICY)
            # Chroma is mocked: these tests are about the names written to the manifest.
            with (
                patch("chromadb.PersistentClient"),
                patch("src.regbot.ingestion.load_sentence_transformer", return_value=model),
            ):
                written = ingest_policy_file(path, store, source_name=source_name)
            chunks = read_manifest(store)
        self.assertGreater(written, 0)
        self.assertEqual(len(chunks), written)
        return chunks

    def test_chunks_are_recorded_under_the_uploaded_filename(self) -> None:
        for chunk in self._ingest_temporary_copy("ga4gh-consent-policy.txt"):
            self.assertEqual(chunk["metadata"]["source"], "ga4gh-consent-policy.txt")
            self.assertEqual(chunk["metadata"]["category"], "ga4gh-consent-policy")
            self.assertTrue(chunk["id"].startswith("ga4gh-consent-policy.txt_"))

    def test_client_side_directory_is_dropped_from_the_name(self) -> None:
        chunks = self._ingest_temporary_copy("C:\\fakepath\\ga4gh-consent-policy.txt")
        self.assertEqual(chunks[0]["metadata"]["source"], "ga4gh-consent-policy.txt")

    def test_file_name_is_used_without_a_source_name(self) -> None:
        chunks = self._ingest_temporary_copy(None)
        self.assertEqual(chunks[0]["metadata"]["source"], "tmpab12cd34.txt")


class TestIngestionPdf(unittest.TestCase):
    def test_empty_pdf_text_raises_clear_error(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            path = f.name
        try:
            with tempfile.TemporaryDirectory() as store:
                with patch(
                    "src.regbot.ingestion.load_document_pages",
                    return_value=[("", 1)],
                ):
                    from src.regbot.ingestion import ingest_policy_file

                    with self.assertRaises(ValueError) as ctx:
                        ingest_policy_file(path, store)
                    msg = str(ctx.exception).lower()
                    self.assertIn("extractable text", msg)
                    self.assertIn("pdf", msg)
        finally:
            os.unlink(path)


class TestNothingIndexed(unittest.TestCase):
    """A document that indexes nothing must say so instead of returning 0 quietly."""

    def test_all_chunks_filtered_raises(self) -> None:
        from src.regbot.ingestion import ingest_policy_file

        with tempfile.TemporaryDirectory() as store:
            path = os.path.join(store, "toc.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("Part I\n\nPart II\n\nPart III\n")
            with self.assertRaises(ValueError) as ctx:
                ingest_policy_file(path, store)
            msg = str(ctx.exception).lower()
            self.assertIn("nothing was indexed", msg)
            self.assertIn("toc.txt", msg)

    def test_empty_text_file_raises(self) -> None:
        from src.regbot.ingestion import ingest_policy_file

        with tempfile.TemporaryDirectory() as store:
            path = os.path.join(store, "blank.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("   \n\n")
            with self.assertRaises(ValueError) as ctx:
                ingest_policy_file(path, store)
            self.assertIn("no text", str(ctx.exception).lower())


class TestRunningHeaderRemoval(unittest.TestCase):
    """PDF page headers must not reach chunk text."""

    def test_repeated_short_line_is_stripped(self) -> None:
        from src.regbot.ingestion import _running_lines, _strip_running_lines

        pages = [f"CONSENT POLICY\nbody of page {i} with real content here." for i in range(6)]
        running = _running_lines(pages)
        self.assertIn("CONSENT POLICY", running)
        self.assertNotIn("CONSENT POLICY", _strip_running_lines(pages[0], running))
        self.assertIn("body of page 0", _strip_running_lines(pages[0], running))

    def test_long_repeated_line_is_kept(self) -> None:
        # Body text can legitimately repeat; only short lines are treated as furniture.
        from src.regbot.ingestion import _running_lines

        long_line = "This substantive sentence about data protection obligations repeats verbatim."
        self.assertNotIn(long_line, _running_lines([long_line] * 6))

    def test_short_documents_are_left_alone(self) -> None:
        from src.regbot.ingestion import _running_lines

        self.assertEqual(_running_lines(["Header\nbody"] * 2), set())

    def test_line_on_a_minority_of_pages_is_kept(self) -> None:
        from src.regbot.ingestion import _running_lines

        pages = ["Appendix\nbody"] + ["other body text here"] * 9
        self.assertNotIn("Appendix", _running_lines(pages))


class TestPdfTextCleanup(unittest.TestCase):
    def test_statutory_contents_pages_are_removed_before_operative_text(self) -> None:
        from src.regbot.ingestion import _strip_pdf_front_matter

        pages = [
            "Cover page",
            "ARRANGEMENT OF SECTIONS\n1. Short title\n2. Interpretation",
            "Part 2\n3. Consent\n4. Protection",
            "An Act to regulate health information.\nBe it enacted by Parliament",
            "1. This Act is the Health Information Act.",
        ]
        cleaned = _strip_pdf_front_matter(pages)
        self.assertEqual(cleaned[:3], ["", "", ""])
        self.assertIn("An Act to", cleaned[3])
        self.assertEqual(cleaned[4], pages[4])

    def test_collapsed_statutory_opening_still_removes_only_front_matter(self) -> None:
        from src.regbot.ingestion import _strip_pdf_front_matter

        pages = [
            "Cover page",
            "ARRANGEMENT OF SECTIONS\n1. Short title",
            "Part 2\n3. Consent",
            "No. 1 of 2026.\nAnActtoprovideforanationalelectronicrecordssystem",
            "Substantive provisions",
        ]
        cleaned = _strip_pdf_front_matter(pages)
        self.assertEqual(cleaned[:3], ["", "", ""])
        self.assertEqual(cleaned[3:], pages[3:])
        self.assertEqual(_strip_pdf_front_matter(pages[2:]), pages[2:])

    def test_non_statutory_document_is_unchanged(self) -> None:
        from src.regbot.ingestion import _strip_pdf_front_matter

        pages = ["Contents", "Policy recommendations", "Substantive guidance"]
        self.assertEqual(_strip_pdf_front_matter(pages), pages)

    def test_dotted_table_of_contents_is_removed_before_preamble(self) -> None:
        from src.regbot.ingestion import _strip_pdf_front_matter

        pages = [
            "Guidelines cover",
            "Table of Contents\nPreamble ........ 1\nChapter 1 ........ 3\nChapter 2 ........ 8",
            "More entries ........ 10\nConsent ........ 12\nReview ........ 14",
            "1 Preamble Through the development of medical science, these guidelines apply.",
        ]
        cleaned = _strip_pdf_front_matter(pages)
        self.assertEqual(cleaned[:3], ["", "", ""])
        self.assertTrue(cleaned[3].startswith("1 Preamble"))

    def test_audited_pypdf_word_splits_are_repaired(self) -> None:
        from src.regbot.ingestion import _repair_pdf_text

        text = "ST A TUTES: an of fence may be subject to re view by a Resear ch officer."
        repaired = _repair_pdf_text(text)
        self.assertIn("STATUTES", repaired)
        self.assertIn("offence", repaired)
        self.assertIn("review", repaired)
        self.assertIn("Research", repaired)

    def test_plain_extraction_drops_line_end_spaces(self) -> None:
        from src.regbot.ingestion import _load_pdf

        page = Mock()
        page.extract_text.return_value = "Consent must be \ninformed.\t\n \n  Indented line  "
        with patch("src.regbot.ingestion.PdfReader", return_value=Mock(pages=[page])):
            result = _load_pdf("stub.pdf")
        self.assertEqual(result, [("Consent must be\ninformed.\n\n  Indented line", 1)])
        page.extract_text.assert_called_once_with()


class TestStatutoryLayoutFallback(unittest.TestCase):
    def _numbered_lines(self, side: str, numbers=(5, 10, 15)) -> str:
        lines = ["            Substantive body text." for _ in range(11)]
        for row, number in zip((0, 5, 10), numbers):
            if side == "left":
                lines[row] = f"{number:2}          Substantive body text."
            else:
                lines[row] = f"Substantive body text.{number:>40}"
        return "\n".join(lines)

    def test_removes_confirmed_left_and_right_margin_runs(self) -> None:
        from src.regbot.ingestion import _clean_statutory_layout

        for side in ("left", "right"):
            with self.subTest(side=side):
                cleaned = _clean_statutory_layout(self._numbered_lines(side))
                self.assertEqual(cleaned.splitlines(), ["Substantive body text."] * 11)

    def test_keeps_nonsequential_numbers_and_short_runs(self) -> None:
        from src.regbot.ingestion import _clean_statutory_layout

        for side in ("left", "right"):
            for numbers in ((5, 15, 25), (5, 10)):
                with self.subTest(side=side, numbers=numbers):
                    text = self._numbered_lines(side, numbers)
                    self.assertEqual(
                        _clean_statutory_layout(text),
                        "\n".join(" ".join(line.split()) for line in text.splitlines()),
                    )

    def test_keeps_table_values_even_when_aligned_and_increasing_by_five(self) -> None:
        from src.regbot.ingestion import _clean_statutory_layout

        for text in (
            "Population A               5\nPopulation B              10\nPopulation C              15",
            " 5      Population A\n10      Population B\n15      Population C",
        ):
            self.assertEqual(
                _clean_statutory_layout(text),
                "\n".join(" ".join(line.split()) for line in text.splitlines()),
            )

    def test_keeps_numbers_inside_the_body_column(self) -> None:
        from src.regbot.ingestion import _clean_statutory_layout

        for side in ("left", "right"):
            with self.subTest(side=side):
                lines = self._numbered_lines(side).splitlines()
                lines[1] = "Text entering the apparent margin. " * 3
                text = "\n".join(lines)
                self.assertEqual(
                    _clean_statutory_layout(text),
                    "\n".join(" ".join(line.split()) for line in lines),
                )

    def test_fallback_requires_prior_statutory_contents_and_collapsed_opening(self) -> None:
        from src.regbot.ingestion import _needs_statutory_layout

        self.assertTrue(
            _needs_statutory_layout(["ARRANGEMENT OF SECTIONS", "AnActtoprovideforhealth"])
        )
        for pages in (
            ["Contents", "AnActtoprovideforhealth"],
            ["ARRANGEMENT OF SECTIONS", "An Act to provide for health"],
            ["AnActtoprovideforhealth", "ARRANGEMENT OF SECTIONS"],
        ):
            with self.subTest(pages=pages):
                self.assertFalse(_needs_statutory_layout(pages))

    def test_pdf_fallback_restores_words_and_preserves_original_page_numbers(self) -> None:
        from src.regbot.ingestion import _load_pdf

        cover, body = Mock(), Mock()
        for page in (cover, body):
            page._layout_mode_fonts.return_value = {}
        cover.extract_text.side_effect = ["ARRANGEMENT OF SECTIONS", "ARRANGEMENT OF SECTIONS"]
        body.extract_text.side_effect = [
            "AnActtoprovideforhealthinformation",
            "  An   Act   to   provide   for   health   information.\n"
            + self._numbered_lines("right"),
        ]
        with patch("src.regbot.ingestion.PdfReader", return_value=Mock(pages=[cover, body])):
            result = _load_pdf("stub.pdf")
        self.assertEqual(result[0], ("", 1))
        self.assertEqual(result[1][1], 2)
        self.assertTrue(result[1][0].startswith("An Act to provide for health information."))
        self.assertNotIn("15", result[1][0])
        for page in (cover, body):
            self.assertEqual(
                page.extract_text.call_args_list,
                [call(), call(extraction_mode="layout", layout_mode_space_vertically=False)],
            )

    def test_normal_pdf_does_not_use_layout_mode(self) -> None:
        from src.regbot.ingestion import _load_pdf

        cover, body = Mock(), Mock()
        cover.extract_text.return_value = "ARRANGEMENT OF SECTIONS"
        body.extract_text.return_value = "An Act to provide for health information."
        with patch("src.regbot.ingestion.PdfReader", return_value=Mock(pages=[cover, body])):
            result = _load_pdf("stub.pdf")
        self.assertEqual(result, [("", 1), (body.extract_text.return_value, 2)])
        cover.extract_text.assert_called_once_with()
        body.extract_text.assert_called_once_with()


class TestLayoutSpaceWidth(unittest.TestCase):
    """Composite fonts without a space glyph still yield word gaps in layout mode."""

    @staticmethod
    def _font(sub_type: str, character_map: dict, code_0x20_width: int) -> SimpleNamespace:
        widths = {"default": 778}
        if code_0x20_width:
            widths[" "] = code_0x20_width
        return SimpleNamespace(
            sub_type=sub_type,
            character_map=character_map,
            character_widths=widths,
            space_char=" ",
            space_width=code_0x20_width or 389,
        )

    def test_only_fonts_measuring_a_letter_as_the_space_are_corrected(self) -> None:
        from src.regbot.ingestion import _layout_fonts_with_word_gaps

        fonts = {
            "letter": self._font("Type0", {" ": "V"}, 722),
            "mapped": self._font("Type0", {"\x03": " ", " ": "V"}, 722),
            "no_glyph": self._font("Type0", {"!": "e"}, 0),
            "simple": self._font("TrueType", {}, 250),
        }
        page = Mock()
        page._layout_mode_fonts.return_value = fonts
        self.assertIs(_layout_fonts_with_word_gaps(page), fonts)

        self.assertEqual(fonts["letter"].space_width, 250)
        self.assertNotEqual(fonts["letter"].space_char, " ")
        self.assertEqual(fonts["letter"].character_widths[" "], 722)
        for name, width in (("mapped", 722), ("no_glyph", 389), ("simple", 250)):
            with self.subTest(font=name):
                self.assertEqual(fonts[name].space_char, " ")
                self.assertEqual(fonts[name].space_width, width)

    def test_singapore_statute_keeps_word_spacing(self) -> None:
        # Runs the installed pypdf on a corpus PDF, so a release that changes layout-mode
        # spacing or the font hook fails here rather than in the rebuilt store.
        from pypdf import PdfReader
        from src.regbot.ingestion import _clean_statutory_layout, _extract_layout_text

        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data/corpus/P2/SG/human-biomedical-research-act-2015.pdf",
        )
        text = _clean_statutory_layout(_extract_layout_text(PdfReader(path).pages[8]))
        self.assertIn("“minor” means a person who is below 21 years of age and who", text)
        self.assertIn("psychological examinations or tests;", text)
        self.assertNotRegex(text, r"[A-Za-z]{24,}")


class TestCitableContent(unittest.TestCase):
    """Structural leftovers are not evidence; genuinely short provisions are."""

    def test_rejects_page_labels_and_provenance(self) -> None:
        from src.regbot.ingestion import has_citable_content

        for junk in (
            "9 Appendix 2",
            "Source: https://publications.europa.eu/resource/celex/32016R0679",
            "--- Retrieved: 2026-07-28",
        ):
            self.assertFalse(has_citable_content(junk), f"accepted junk: {junk!r}")

    def test_keeps_genuinely_short_provisions(self) -> None:
        from src.regbot.ingestion import has_citable_content

        # Taiwan PDPA Article 36 really is one sentence — dropping a rule is the worse error.
        self.assertTrue(
            has_citable_content(
                "Article 36 The statute of limitation for each data subject to exercise "
                "the right to claim damages shall be calculated separately."
            )
        )

    def test_url_does_not_count_towards_the_word_budget(self) -> None:
        from src.regbot.ingestion import has_citable_content

        self.assertFalse(
            has_citable_content("See https://example.org/a/very/long/path/with/many/segments")
        )

    def test_keeps_cjk_provision_without_whitespace(self) -> None:
        from src.regbot.ingestion import has_citable_content

        self.assertTrue(
            has_citable_content(
                "第三十七条网络数据处理者向境外提供重要数据的，应当通过数据出境安全评估。"
            )
        )
        self.assertFalse(has_citable_content("第三章重要数据安全"))


if __name__ == "__main__":
    unittest.main()


class TestLayoutExtractionTriggers(unittest.TestCase):
    """Version-dependent pypdf failures are recognised from the text, not the release."""

    WORD_PER_LINE = "Introduction\n \nIn\n \nthe\n \nmidst\n \nof\n \na\n \nglobal\n \npandemic,\n"
    COLLAPSED = "26.—(1) Anorganisationmustnottransferanypersonaldatatoa country outside"
    NORMAL = "An organisation must not transfer any personal data to a country outside."

    def test_one_word_per_line_triggers_layout_mode(self) -> None:
        from src.regbot.ingestion import _layout_extraction_reason, _single_token_line_share

        pages = [self.WORD_PER_LINE] * 3
        self.assertGreaterEqual(_single_token_line_share(pages), 0.6)
        self.assertEqual(_layout_extraction_reason(pages), "one word per line")

    def test_collapsed_word_spacing_triggers_layout_mode(self) -> None:
        from src.regbot.ingestion import _collapsed_spacing_per_mille, _layout_extraction_reason

        pages = [self.COLLAPSED + "\n" + self.NORMAL] * 3
        self.assertGreaterEqual(_collapsed_spacing_per_mille(pages), 5.0)
        self.assertEqual(_layout_extraction_reason(pages), "collapsed word spacing")

    def test_normal_text_keeps_plain_mode(self) -> None:
        from src.regbot.ingestion import _layout_extraction_reason

        pages = [self.NORMAL + "\nSecond line of ordinary body text here.\n"] * 3
        self.assertIsNone(_layout_extraction_reason(pages))

    def test_word_per_line_pdf_is_re_extracted_in_layout_mode(self) -> None:
        from src.regbot.ingestion import _load_pdf

        page = Mock()
        page._layout_mode_fonts.return_value = {}
        page.extract_text.side_effect = [
            self.WORD_PER_LINE,
            "Introduction\n\nIn the midst of a global pandemic, we need collaboration.",
        ]
        with patch("src.regbot.ingestion.PdfReader", return_value=Mock(pages=[page])):
            result = _load_pdf("stub.pdf")
        self.assertEqual(result[0][1], 1)
        self.assertIn("In the midst of a global pandemic", result[0][0])
        self.assertEqual(
            page.extract_text.call_args_list,
            [call(), call(extraction_mode="layout", layout_mode_space_vertically=False)],
        )

    def test_running_line_stripper_keeps_lone_lower_case_words(self) -> None:
        from src.regbot.ingestion import _running_lines

        pages = ["the\nCONSENT POLICY\nbody text about the study\n"] * 4
        running = _running_lines(pages)
        self.assertIn("CONSENT POLICY", running)
        self.assertNotIn("the", running)
