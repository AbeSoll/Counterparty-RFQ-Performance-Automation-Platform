"""RFQ history dialog: revision count shown, badges legible in the light theme (static checks)."""
from pathlib import Path
import re
import unittest

WEB = Path(__file__).resolve().parents[1] / 'web'


class RevisionHistoryDialogTests(unittest.TestCase):
    def setUp(self):
        self.js = (WEB / 'app.js').read_text(encoding='utf-8')
        self.css = (WEB / 'styles.css').read_text(encoding='utf-8')

    def test_total_revisions_never_renders_undefined(self):
        # The API returns the revisions list; it has no total_revisions field.
        self.assertRegex(self.js, r'Total Revisions: \$\{data\.total_revisions \?\? data\.revisions\?\.length \?\? 0\}')

    def test_batch_id_is_escaped_and_themed_by_class_not_a_fixed_colour(self):
        self.assertIn('<code class="rev-batch-id">${escHtml(rev.batch_id)}</code>', self.js)
        self.assertNotIn('style="font-size:11px; color:#38bdf8;">${rev.batch_id}', self.js)

    def test_every_origin_badge_has_a_light_theme_colour(self):
        for selector in ('.rev-origin-baseline', '.rev-origin-manual', '.rev-origin-import',
                         '.rev-badge-active', '.rev-batch-id'):
            with self.subTest(selector=selector):
                self.assertRegex(self.css, r'\[data-theme="light"\] ' + re.escape(selector) + r' \{ color: #[0-9a-f]{6}; \}')


if __name__ == '__main__':
    unittest.main()
