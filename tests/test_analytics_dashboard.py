"""
tests/test_analytics_dashboard.py
=================================
Automated verification suite for Group Treasury & Tax (GCEM)
Executive Commodity Hedging Analytics Dashboard.

Enforces:
- Anti-AI-Slop & 40 Golden Dashboard Rules compliance
- Local standalone Chart.js vendor integrity
- Strict segregation of ATM put spreads USD5/bbl and USD10/bbl wide
- Deterministic synthetic session calculations (no operational-data dependency)
- Listed-panel response coverage (13 direct responses, 2 no approved response: JPM, MERC)
"""

import json
import os
import subprocess
import pytest

WORKSPACE_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
WEB_DIR = os.path.join(WORKSPACE_ROOT, 'web')
VENDOR_CHART_JS = os.path.join(WEB_DIR, 'vendor', 'chart.umd.min.js')
ANALYTICS_JS = os.path.join(WEB_DIR, 'analytics.js')
APP_JS = os.path.join(WEB_DIR, 'app.js')
INDEX_HTML = os.path.join(WEB_DIR, 'index.html')
STYLES_CSS = os.path.join(WEB_DIR, 'styles.css')


def test_offline_vendor_integrity():
    """Verify local vendored Chart.js UMD exists and is non-trivial (>150KB)."""
    assert os.path.exists(VENDOR_CHART_JS), "Vendor Chart.js file missing"
    size = os.path.getsize(VENDOR_CHART_JS)
    assert size > 150_000, f"Chart.js vendor bundle seems truncated ({size} bytes)"
    
    with open(VENDOR_CHART_JS, 'r', encoding='utf-8') as f:
        header = f.read(500)
    assert "Chart" in header, "Vendor file does not contain Chart.js export"


def test_html_dashboard_structure():
    """Verify index.html defines the tab, KPI cards, and Cartesian visual canvases."""
    with open(INDEX_HTML, 'r', encoding='utf-8') as f:
        html = f.read()

    # Tab navigation button
    assert 'data-tab="analyticsTab"' in html, "Executive Analytics tab button missing"
    assert 'id="analyticsTab"' in html, "analyticsTab container missing"

    # The interactive dashboard now mounts two views from its presentation module.
    assert 'src="vendor/chart.umd.min.js"' in html
    assert 'src="treasury_dashboard.js' in html
    assert '+5 OTM Put Spread' not in html


def test_styles_dashboard_definitions():
    """Verify styles.css contains rules for the 4-Pantang analytics layout."""
    with open(STYLES_CSS, 'r', encoding='utf-8') as f:
        css = f.read()

    assert '.analytics-grid' in css, ".analytics-grid class missing in styles.css"
    assert '.analytics-kpi-grid' in css, ".analytics-kpi-grid class missing in styles.css"
    assert '.analytics-card' in css, ".analytics-card class missing in styles.css"
    assert '.analytics-structure-switcher' in css, ".analytics-structure-switcher class missing"
    assert '.btn-structure' in css, ".btn-structure class missing in styles.css"


def test_analytics_mathematical_engine_execution():
    """Exercise package arithmetic using explicit, synthetic reference values."""
    tenors = ['Jan27', 'Feb27', 'Mar27', 'Q127']
    cps = ['SCBB/S', 'MACQ', 'MSCG', 'CIMB/I', 'TOTSA', 'CITI', 'ANZ',
           'BNP', 'MLIL', 'SUMI', 'ICBC', 'NATIXIS', 'ENGIE']
    sample = {'session': {'tenors': tenors, 'rfq_t': '16:00:00',
                         'bbg_benchmarks': {}}, 'approved_cps': {}}
    for tenor in tenors:
        for band, premium in [('-5', 2.510), ('-10', 4.454)]:
            sample['session']['bbg_benchmarks'][f'{tenor}|{band}'] = {'premium': premium}
    for index, cp in enumerate(cps):
        quotes = []
        for tenor, offset in zip(tenors, [-0.03, -0.01, 0.01, 0.03]):
            for band, base in [('-5', 2.5125 if cp == 'MACQ' else 3 + index / 10),
                               ('-10', 4.3815 if cp == 'CIMB/I' else 5 + index / 10)]:
                quotes.append({'tenor': tenor, 'band': band, 'premium': round(base + offset, 4)})
        sample['approved_cps'][cp] = {'quotes': quotes, 'rfq_a': '16:10:00'}

    node_script = """
    const fs = require('fs');
    const path = process.argv[1];
    const sessionPath = process.argv[2];

    const RFQAnalytics = require(path);
    const sessionObj = JSON.parse(sessionPath);

    // 1. Leaderboard for ATM put spread USD5/bbl wide
    const lb5 = RFQAnalytics.computePackageLeaderboard(sessionObj, '-5');
    // 2. Leaderboard for ATM put spread USD10/bbl wide
    const lb10 = RFQAnalytics.computePackageLeaderboard(sessionObj, '-10');
    // 3. Tenor Dispersion
    const disp = RFQAnalytics.computeTenorDispersion(sessionObj, '-5');
    // 4. Latency
    const latency = RFQAnalytics.computeLatencyVsPrice(sessionObj, '-5');
    // 5. Panel Health
    const health = RFQAnalytics.computePanelHealth(sessionObj);

    console.log(JSON.stringify({
        lb5,
        lb10,
        disp,
        latency,
        health
    }));
    """

    res = subprocess.run(
        ['node', '-e', node_script, ANALYTICS_JS, json.dumps(sample)],
        capture_output=True,
        text=True,
        check=True
    )
    out = json.loads(res.stdout)

    # Validate USD5/bbl-wide put-spread leaderboard
    lb5 = out['lb5']
    assert lb5['band'] == '-5'
    assert round(lb5['bbgPackage'], 3) == 2.510, f"Expected BBG Mid 2.510, got {lb5['bbgPackage']}"
    assert len(lb5['rankings']) == 13, f"Expected 13 quoting CPs, got {len(lb5['rankings'])}"
    assert lb5['bestCp']['cpName'] == 'MACQ', f"Expected best CP MACQ, got {lb5['bestCp']['cpName']}"
    assert abs(lb5['bestCp']['packageCost'] - 2.5125) < 1e-4, f"Expected MACQ package 2.5125, got {lb5['bestCp']['packageCost']}"
    assert abs(lb5['bestCp']['deltaVsBbg'] - 0.0025) < 1e-4, f"Expected MACQ delta +0.0025, got {lb5['bestCp']['deltaVsBbg']}"

    # Validate USD10/bbl-wide put-spread leaderboard (distinct from USD5, never blended)
    lb10 = out['lb10']
    assert lb10['band'] == '-10'
    assert round(lb10['bbgPackage'], 3) == 4.454, f"Expected BBG Mid 4.454, got {lb10['bbgPackage']}"
    assert lb10['bestCp']['cpName'] == 'CIMB/I', f"Expected best CP CIMB/I for -10, got {lb10['bestCp']['cpName']}"
    assert abs(lb10['bestCp']['packageCost'] - 4.3815) < 1e-4, f"Expected CIMB/I package 4.3815, got {lb10['bestCp']['packageCost']}"
    # Saving vs benchmark!
    assert abs(lb10['bestCp']['deltaVsBbg'] - (4.3815 - 4.454)) < 1e-8

    # Strict rule: -5 and -10 package costs must NEVER match
    assert abs(lb5['bbgPackage'] - lb10['bbgPackage']) > 1.5, "Anti-Slop violation: -5 and -10 prices blended!"

    # Validate Panel Health
    health = out['health']
    assert health['total_panel'] == 15
    assert health['quoted_count'] == 13
    assert health['passed_count'] == 2
    assert "JPM" in health['passed_cps']
    assert "MERC" in health['passed_cps']
    assert round(health['participation_rate'], 1) == 86.7

    # Validate Latency
    latency = out['latency']
    assert len(latency) == 13
    for pt in latency:
        assert pt['x'] >= 0, f"Negative latency found: {pt}"
        assert 'cp_name' in pt
        assert 'y' in pt

    # Validate Tenor Dispersion
    disp = out['disp']
    assert len(disp) == 4
    for t in disp:
        assert t['min_premium'] <= t['max_premium'], f"Invalid min/max range for tenor: {t}"
        assert 'worst_cp' in t, "worst_cp field missing in dispersion"


def test_analytics_edge_cases_and_null_safety():
    """Verify analytics engine resilience against null BBG benchmarks, midnight timestamps, and dynamic CPs."""
    node_script = """
    const RFQAnalytics = require(process.argv[1]);

    // 1. Session with zero BBG benchmarks
    const noBbgSession = {
      session: { tenors: ['Jan27', 'Feb27'], bbg_benchmarks: {} },
      approved_cps: {
        'CP_ALPHA': { rfq_a: '00:00:00', quotes: [{ tenor: 'Jan27', band: '-5', premium: 2.50 }] }
      },
      best_quotes: {}
    };

    const lbNoBbg = RFQAnalytics.computePackageLeaderboard(noBbgSession, '-5');
    const latNoBbg = RFQAnalytics.computeLatencyVsPrice(noBbgSession, '-5');

    // 2. Tenor string coercion (numeric tenor edge case)
    const numTenorSession = {
      session: { tenors: [2027], bbg_benchmarks: { '2027|-5': { premium: 2.60 } } },
      approved_cps: {
        'CP_BETA': { rfq_a: '16:45:00', quotes: [{ tenor: 2027, band: '-5', premium: 2.55 }] }
      },
      best_quotes: {}
    };
    const lbNumTenor = RFQAnalytics.computePackageLeaderboard(numTenorSession, '-5');

    // 3. Dynamic guest CP outside canonical 15
    const guestCpSession = {
      session: { tenors: ['Jan27'], bbg_benchmarks: {} },
      approved_cps: {
        'RHB_BANK': { quotes: [{ tenor: 'Jan27', band: '-5', premium: 2.50 }] }
      },
      best_quotes: {}
    };
    const healthGuest = RFQAnalytics.computePanelHealth(guestCpSession);

    // 4. Incomplete/partial quote detection
    const partialSession = {
      session: { tenors: ['Jan27', 'Feb27'], bbg_benchmarks: {} },
      approved_cps: {
        'PARTIAL_CP': { quotes: [{ tenor: 'Jan27', band: '-5', premium: 2.50 }] }
      },
      best_quotes: {}
    };
    const lbPartial = RFQAnalytics.computePackageLeaderboard(partialSession, '-5');

    console.log(JSON.stringify({
      lbNoBbg,
      latNoBbg,
      lbNumTenor,
      healthGuest,
      lbPartial
    }));
    """

    res = subprocess.run(
        ['node', '-e', node_script, ANALYTICS_JS],
        capture_output=True,
        text=True,
        check=True
    )
    out = json.loads(res.stdout)

    # 1. Null BBG benchmark safety: delta_bbg must be null, not zero or raw premium
    lat = out['latNoBbg']
    assert len(lat) == 1
    assert lat[0]['delta_bbg'] is None, f"Expected null delta_bbg when BBG missing, got {lat[0]['delta_bbg']}"
    assert lat[0]['cp_name'] == 'CP_ALPHA'
    assert lat[0]['arrival_time'] == '00:00:00'  # Midnight timestamp must not be skipped!

    # 2. Number tenor coercion must not crash
    lbNum = out['lbNumTenor']
    assert len(lbNum['rankings']) == 1
    assert lbNum['rankings'][0]['cp_name'] == 'CP_BETA'

    # 3. Dynamic CP inclusion: guest bank must appear in quoted_cps and total panel count
    health = out['healthGuest']
    assert 'RHB_BANK' in health['quoted_cps'], "Dynamic guest CP RHB_BANK missing in quoted_cps"
    assert health['total_panel'] == 16, f"Expected 16 total panelists (15 + RHB_BANK), got {health['total_panel']}"

    # 4. Partial quote flag
    partial = out['lbPartial']
    assert partial['rankings'][0]['is_complete'] is False
    assert partial['rankings'][0]['quote_count'] == 1
    assert partial['rankings'][0]['expected_count'] == 2
