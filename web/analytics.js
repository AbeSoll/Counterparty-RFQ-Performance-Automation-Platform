/**
 * analytics.js — Treasury & Commodity Hedging Analytics Engine
 * ============================================================
 * Implements mathematical models and Chart.js visualizations for
 * Group Treasury & Tax (GCEM) Brent APO Put Spread RFQ Operations.
 *
 * Enforces Anti-AI-Slop and 40 Golden Dashboard Rules:
 * - Pure Cartesian 2D charts (Zero 3D, Zero Pie charts)
 * - Strict segregation of ATM put spreads — USD5/bbl and USD10/bbl wide
 * - Exact units: USD/bbl (3 decimals for premiums, 2 decimals for strikes), minutes/seconds
 * - Institutional color palette: Green (#10b981) for favourable benchmark-relative delta, Amber (#f59e0b) for tolerance,
 *   Accent (#0ea5e9/#38bdf8) for active benchmark
 */

(function (global) {
  'use strict';

  const CANONICAL_15_CPS = [
    "SCBB/S", "MACQ", "MSCG", "CIMB/I", "JPM",
    "TOTSA", "CITI", "ANZ", "BNP", "MLIL",
    "MERC", "SUMI", "ICBC", "NATIXIS", "ENGIE"
  ];

  const NON_ISDA_SET = new Set(["MERC", "SUMI", "ICBC", "NATIXIS", "ENGIE"]);

  // Active Chart.js instances (destroyed before re-render)
  function financialFontFamily() {
    const raw = getComputedStyle(document.documentElement).getPropertyValue('--font-mono');
    return raw.split(',')[0].replace(/['"]/g, '').trim() || 'sans-serif';
  }

  const chartInstances = {
    leaderboard: null,
    tenorDispersion: null,
    latency: null,
    panelHealth: null,
  };

  /**
   * Helper to parse HH:MM:SS string to total seconds from midnight
   */
  function timeStringToSeconds(str) {
    if (!str || typeof str !== 'string') return null;
    const parts = str.trim().split(':').map(Number);
    if (parts.length < 2 || parts.some(isNaN)) return null;
    const h = parts[0] || 0;
    const m = parts[1] || 0;
    const s = parts[2] || 0;
    return h * 3600 + m * 60 + s;
  }

  function elapsedSeconds(sent, arrived) {
    if (sent == null || arrived == null) return null;
    let delta = arrived - sent;
    if (delta < 0) delta += 24 * 60 * 60;
    return delta;
  }

  function eligibleQuote(q, includeSynthetic = false) {
    if (!q || !Number.isFinite(Number(q.premium)) || Number(q.premium) <= 0) return false;
    return includeSynthetic || !q.is_synthetic;
  }

  /**
   * Format premium number to fixed 2 decimals for presentation.
   */
  function formatPremium(val) {
    const num = Number(val);
    if (!Number.isFinite(num)) return '—';
    return num.toFixed(2);
  }

  /**
   * Format benchmark-relative delta with sign (+/-) and 2 decimals.
   */
  function formatDelta(val) {
    const num = Number(val);
    if (!Number.isFinite(num)) return '—';
    const sign = num > 0 ? '+' : '';
    return `${sign}${num.toFixed(2)}`;
  }

  // ================================================================
  // Financial Analytics Calculations
  // ================================================================

  /**
   * Computes the Best Execution Package Leaderboard
   * @param {Object} data - payload from /api/summary
   * @param {string} band - '-5' or '-10'
   */
  function computePackageLeaderboard(data, band = '-5') {
    if (!data) return null;
    const approved = data.approved_cps || {};
    const bbg = (data.session && data.session.bbg_benchmarks) || {};
    const tenors = data.session?.tenors || ['Jan27', 'Feb27', 'Mar27', 'Q127'];

    // 1. Calculate BBG Package Reference (Mean of benchmark premiums for this band)
    let bbgSum = 0;
    let bbgCount = 0;
    const bbgTenorMap = {};
    tenors.forEach(t => {
      const key = `${t}|${band}`;
      const prem = Number(bbg[key]?.premium);
      if (Number.isFinite(prem)) {
        bbgSum += prem;
        bbgCount++;
        bbgTenorMap[t] = prem;
      }
    });
    const bbgPackage = bbgCount > 0 ? Math.round((bbgSum / bbgCount) * 10000) / 10000 : null;

    // 2. Calculate CP Package Cost
    const cpResults = [];
    const cleanT = (t) => String(t || '').replace(/\s*Avg$/i, '').trim().toLowerCase();

    Object.entries(approved).forEach(([cpName, cpObj]) => {
      const quotes = cpObj.quotes || [];
      const cpTenorQuotes = {};
      let cpSum = 0;
      let matchCount = 0;

      tenors.forEach(t => {
        const match = quotes.find(q => cleanT(q.tenor) === cleanT(t) && q.band === band && eligibleQuote(q));
        if (match && Number.isFinite(Number(match.premium))) {
          const p = Number(match.premium);
          cpTenorQuotes[t] = p;
          cpSum += p;
          matchCount++;
        }
      });

      if (matchCount > 0) {
        const avgPrem = Math.round((cpSum / matchCount) * 10000) / 10000;
        const deltaBbg = bbgPackage !== null ? Math.round((avgPrem - bbgPackage) * 10000) / 10000 : null;
        const isdaCategory = (cpObj.isda === false || cpObj.isda_status === 'Non-ISDA' || NON_ISDA_SET.has(cpName)) ? 'Non-ISDA' : 'ISDA';
        cpResults.push({
          cp_name: cpName,
          cpName: cpName,
          isda_category: isdaCategory,
          isda: isdaCategory,
          avg_premium: avgPrem,
          packageCost: avgPrem,
          delta_bbg: deltaBbg,
          deltaVsBbg: deltaBbg,
          is_complete: matchCount === tenors.length,
          isComplete: matchCount === tenors.length,
          quote_count: matchCount,
          quotesCount: matchCount,
          expected_count: tenors.length,
          tenor_quotes: cpTenorQuotes,
          arrival_time: cpObj.rfq_a || '',
        });
      }
    });

    // Sort strictly lowest premium first (Rank 1)
    cpResults.sort((a, b) => a.avg_premium - b.avg_premium);
    cpResults.forEach((r, idx) => { r.rank = idx + 1; });

    const best = cpResults[0] || null;
    const worst = cpResults.length > 0 ? cpResults[cpResults.length - 1] : null;

    return {
      band,
      bbg_package: bbgPackage,
      bbgPackage: bbgPackage,
      leaderboard: cpResults,
      rankings: cpResults,
      best_cp: best ? best.cp_name : '—',
      bestCp: best,
      best_premium: best ? best.avg_premium : null,
      savings_vs_bbg: (best && bbgPackage !== null) ? Math.round((bbgPackage - best.avg_premium) * 10000) / 10000 : null,
      savingsVsBbg: (best && bbgPackage !== null) ? Math.round((bbgPackage - best.avg_premium) * 10000) / 10000 : null,
      min_premium: best ? best.avg_premium : null,
      max_premium: worst ? worst.avg_premium : null,
      spread_range: (best && worst) ? Math.round((worst.avg_premium - best.avg_premium) * 10000) / 10000 : null,
      spreadRange: (best && worst) ? Math.round((worst.avg_premium - best.avg_premium) * 10000) / 10000 : null,
    };
  }

  /**
   * Computes per-tenor price dispersion across all counterparties
   * @param {Object} data - payload from /api/summary
   * @param {string} band - '-5' or '-10'
   */
  function computeTenorDispersion(data, band = '-5') {
    if (!data) return [];
    const approved = data.approved_cps || {};
    const bbg = (data.session && data.session.bbg_benchmarks) || {};
    const tenors = data.session?.tenors || ['Jan27', 'Feb27', 'Mar27', 'Q127'];
    const cleanT = (t) => String(t || '').replace(/\s*Avg$/i, '').trim().toLowerCase();

    return tenors.map(tenor => {
      const key = `${tenor}|${band}`;
      const bbgPrem = Number(bbg[key]?.premium);
      const cpQuotes = [];

      Object.entries(approved).forEach(([cpName, cpObj]) => {
        const match = (cpObj.quotes || []).find(q => cleanT(q.tenor) === cleanT(tenor) && q.band === band && eligibleQuote(q));
        if (match && Number.isFinite(Number(match.premium))) {
          const isdaCategory = (cpObj.isda === false || cpObj.isda_status === 'Non-ISDA' || NON_ISDA_SET.has(cpName)) ? 'Non-ISDA' : 'ISDA';
          cpQuotes.push({
            cp_name: cpName,
            premium: Number(match.premium),
            isda_category: isdaCategory,
          });
        }
      });

      cpQuotes.sort((a, b) => a.premium - b.premium);
      const best = cpQuotes[0] || null;
      const worst = cpQuotes[cpQuotes.length - 1] || null;

      return {
        tenor,
        band,
        bbg_premium: Number.isFinite(bbgPrem) ? bbgPrem : null,
        quotes: cpQuotes,
        best_cp: best ? best.cp_name : '—',
        bestCp: best ? best.cp_name : '—',
        worst_cp: worst ? worst.cp_name : '—',
        worstCp: worst ? worst.cp_name : '—',
        min_premium: best ? best.premium : null,
        max_premium: worst ? worst.premium : null,
        dispersion: (best && worst) ? Math.round((worst.premium - best.premium) * 10000) / 10000 : null,
      };
    });
  }

  /**
   * Computes latency vs price competitiveness scatter points
   * @param {Object} data - payload from /api/summary
   * @param {string} band - '-5' or '-10'
   */
  function computeLatencyVsPrice(data, band = '-5') {
    if (!data) return [];
    const approved = data.approved_cps || {};
    const bbg = (data.session && data.session.bbg_benchmarks) || {};
    const rfqTStr = data.session?.rfq_t || null;
    const rfqTSec = rfqTStr ? timeStringToSeconds(rfqTStr) : null;
    const tenors = data.session?.tenors || ['Jan27', 'Feb27', 'Mar27', 'Q127'];
    const cleanT = (t) => String(t || '').replace(/\s*Avg$/i, '').trim().toLowerCase();

    // BBG average package
    let bbgSum = 0, bbgCount = 0;
    tenors.forEach(t => {
      const prem = Number(bbg[`${t}|${band}`]?.premium);
      if (Number.isFinite(prem)) { bbgSum += prem; bbgCount++; }
    });
    const bbgPkg = bbgCount > 0 ? Math.round((bbgSum / bbgCount) * 10000) / 10000 : null;

    const points = [];

    Object.entries(approved).forEach(([cpName, cpObj]) => {
      const arrivalStr = cpObj.rfq_a || '';
      const arrivalSec = timeStringToSeconds(arrivalStr);
      if (arrivalSec === null || arrivalSec === undefined) return;

      // Latency in minutes from RFQ.T
      const elapsed = rfqTSec !== null ? elapsedSeconds(rfqTSec, arrivalSec) : null;
      const latencyMinutes = elapsed !== null ? elapsed / 60 : null;

      // Calculate CP Package
      let cpSum = 0, cpCount = 0;
      (cpObj.quotes || []).forEach(q => {
        if (q.band === band && eligibleQuote(q)) {
          cpSum += Number(q.premium);
          cpCount++;
        }
      });

      if (cpCount > 0) {
        const avgPrem = Math.round((cpSum / cpCount) * 10000) / 10000;
        const deltaBbg = bbgPkg !== null ? Math.round((avgPrem - bbgPkg) * 1000) / 1000 : null;
        const isdaCategory = (cpObj.isda === false || cpObj.isda_status === 'Non-ISDA' || NON_ISDA_SET.has(cpName)) ? 'Non-ISDA' : 'ISDA';

        points.push({
          x: latencyMinutes !== null ? Math.round(latencyMinutes * 10) / 10 : 0,
          y: deltaBbg,
          delta_bbg: deltaBbg,
          deltaVsBbg: deltaBbg,
          has_bbg: bbgPkg !== null,
          cp_name: cpName,
          arrival_time: arrivalStr,
          avg_premium: Math.round(avgPrem * 1000) / 1000,
          isda_category: isdaCategory,
        });
      }
    });

    return points;
  }

  /**
   * Computes panel health, response rate, and missed RFQs
   * @param {Object} data - payload from /api/summary
   */
  function computePanelHealth(data) {
    if (!data) return null;
    const approved = data.approved_cps || {};
    const bestQuotes = data.best_quotes || {};
    const authoritativeActivity = new Map(
      Array.isArray(data.cp_summaries)
        ? data.cp_summaries.map(row => [row.cp_name, Boolean(row.has_activity)])
        : []
    );

    // Dynamically include any guest or additional counterparties present in approved_cps
    const allPanelCps = Array.from(new Set([...CANONICAL_15_CPS, ...Object.keys(approved)]));

    const quotedCps = [];
    // Compatibility aliases are retained for older callers, but the domain
    // label is explicitly "No approved response". Missing data is not a pass.
    const noResponseCps = [];

    allPanelCps.forEach(cp => {
      const eligibleCount = approved[cp] && Array.isArray(approved[cp].quotes)
        ? approved[cp].quotes.filter(q => eligibleQuote(q)).length
        : 0;
      const responded = authoritativeActivity.has(cp)
        ? authoritativeActivity.get(cp)
        : eligibleCount > 0;
      if (responded) {
        quotedCps.push(cp);
      } else {
        noResponseCps.push(cp);
      }
    });

    // Count win counts per CP
    const winCounts = {};
    Object.values(bestQuotes).forEach(bq => {
      const winners = Array.isArray(bq.best_cps) ? bq.best_cps : (bq.best_cp ? [bq.best_cp] : []);
      winners.forEach(w => {
        winCounts[w] = (winCounts[w] || 0) + 1;
      });
    });

    const cpBreakdowns = allPanelCps.map(cp => {
      const isQuoted = !!approved[cp];
      const cpObj = approved[cp] || {};
      const isdaCategory = (cpObj.isda === false || cpObj.isda_status === 'Non-ISDA' || NON_ISDA_SET.has(cp)) ? 'Non-ISDA' : 'ISDA';
      return {
        cp_name: cp,
        isda_category: isdaCategory,
        quoted: isQuoted,
        wins: winCounts[cp] || 0,
        quote_count: (cpObj.quotes || []).filter(q => eligibleQuote(q)).length,
      };
    });

    return {
      total_panel: allPanelCps.length,
      quoted_count: quotedCps.length,
      no_response_count: noResponseCps.length,
      listed_panel_coverage: allPanelCps.length > 0 ? (quotedCps.length / allPanelCps.length) * 100 : 0,
      quoted_cps: quotedCps,
      no_response_cps: noResponseCps,
      // Deprecated compatibility fields; do not use these labels in new UI.
      passed_count: noResponseCps.length,
      participation_rate: allPanelCps.length > 0 ? (quotedCps.length / allPanelCps.length) * 100 : 0,
      passed_cps: noResponseCps,
      breakdowns: cpBreakdowns,
    };
  }

  // ================================================================
  // Chart.js Visualizations Rendering
  // ================================================================

  function getThemeColors() {
    const isDark = typeof document !== 'undefined' && document.documentElement
      ? document.documentElement.getAttribute('data-theme') !== 'light'
      : true;
    return {
      isDark,
      textColor: isDark ? '#e5eefb' : '#0f172a',
      mutedColor: isDark ? '#7f8ea8' : '#64748b',
      gridColor: isDark ? 'rgba(148, 163, 184, 0.12)' : 'rgba(148, 163, 184, 0.2)',
      cardBg: isDark ? '#111c2d' : '#ffffff',
      accent: getComputedStyle(document.documentElement).getPropertyValue('--brand-primary').trim(),
      green: '#10b981',
      amber: '#f59e0b',
      red: '#ef4444',
      slate: isDark ? '#475569' : '#94a3b8',
    };
  }

  /**
   * Visual 1: Best Execution Package Leaderboard (Horizontal Bar)
   */
  function renderLeaderboardChart(canvas, leaderboardData) {
    if (!canvas || !window.Chart) return;
    if (chartInstances.leaderboard) chartInstances.leaderboard.destroy();

    if (canvas.getContext) {
      const ctx = canvas.getContext('2d');
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    }

    const colors = getThemeColors();
    if (!leaderboardData || !leaderboardData.leaderboard || !leaderboardData.leaderboard.length) return;

    const items = leaderboardData.leaderboard;
    const labels = items.map(d => {
      const partialTag = !d.is_complete ? ` (${d.quote_count}/${d.expected_count})` : '';
      return `${d.rank}. ${d.cp_name}${partialTag}`;
    });
    const premiums = items.map(d => d.avg_premium);
    const bbgRef = leaderboardData.bbg_package;

    const barColors = items.map(d => {
      if (bbgRef === null) return colors.accent;
      if (d.avg_premium < bbgRef - 0.0001) return colors.green; // cheaper than BBG
      if (Math.abs(d.avg_premium - bbgRef) <= 0.015) return colors.amber; // near BBG (tolerance)
      return colors.slate; // above BBG
    });

    const ctx = canvas.getContext('2d');
    chartInstances.leaderboard = new window.Chart(ctx, {
      type: 'bar',
      data: {
        labels: labels,
        datasets: [{
          label: 'Package Premium ($/bbl)',
          data: premiums,
          backgroundColor: barColors,
          borderRadius: 4,
          borderSkipped: false,
          barThickness: 18,
        }]
      },
      options: {
        indexAxis: 'y',
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (context) => {
                const item = items[context.dataIndex];
                const deltaStr = item.delta_bbg !== null ? ` (${formatDelta(item.delta_bbg)} vs BBG)` : '';
                const partialNote = !item.is_complete ? ` [Partial: ${item.quote_count}/${item.expected_count} tenors]` : '';
                return ` Premium: $${formatPremium(context.raw)}/bbl${deltaStr}${partialNote}`;
              }
            }
          }
        },
        scales: {
          x: {
            grid: { color: colors.gridColor },
            ticks: {
              color: colors.mutedColor,
              font: { family: financialFontFamily(), size: 10 },
              callback: (v) => `$${Number(v).toFixed(2)}`
            }
          },
          y: {
            grid: { display: false },
            ticks: {
              color: colors.textColor,
              font: { family: 'Inter', size: 11, weight: '600' }
            }
          }
        }
      }
    });
  }

  /**
   * Visual 2: Tenor Price Dispersion Matrix (Grouped Bar)
   */
  function renderTenorDispersionChart(canvas, tenorData) {
    if (!canvas || !window.Chart) return;
    if (chartInstances.tenorDispersion) chartInstances.tenorDispersion.destroy();

    if (canvas.getContext) {
      const ctx = canvas.getContext('2d');
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    }

    const colors = getThemeColors();
    if (!tenorData || !tenorData.length) return;

    const labels = tenorData.map(t => t.tenor);
    const minValues = tenorData.map(t => t.min_premium);
    const bbgValues = tenorData.map(t => t.bbg_premium);
    const maxValues = tenorData.map(t => t.max_premium);

    const ctx = canvas.getContext('2d');
    chartInstances.tenorDispersion = new window.Chart(ctx, {
      type: 'bar',
      data: {
        labels: labels,
        datasets: [
          {
            label: 'Best Quote ($/bbl)',
            data: minValues,
            backgroundColor: colors.green,
            borderRadius: 4,
            barPercentage: 0.7,
            categoryPercentage: 0.7,
          },
          {
            label: 'Bloomberg Mid ($/bbl)',
            data: bbgValues,
            backgroundColor: colors.accent,
            borderRadius: 4,
            barPercentage: 0.7,
            categoryPercentage: 0.7,
          },
          {
            label: 'Highest Quote ($/bbl)',
            data: maxValues,
            backgroundColor: colors.slate,
            borderRadius: 4,
            barPercentage: 0.7,
            categoryPercentage: 0.7,
          }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: {
            display: true,
            position: 'top',
            labels: {
              color: colors.textColor,
              boxWidth: 12,
              font: { family: 'Inter', size: 11, weight: '600' }
            }
          },
          tooltip: {
            callbacks: {
              label: (context) => {
                const t = tenorData[context.dataIndex];
                if (context.datasetIndex === 0) {
                  return ` Best: $${formatPremium(context.raw)}/bbl (${t.best_cp})`;
                }
                if (context.datasetIndex === 1) {
                  return ` BBG Mid: $${formatPremium(context.raw)}/bbl`;
                }
                const spread = t.dispersion !== null ? ` · Spread: $${formatPremium(t.dispersion)}` : '';
                const worstName = t.worst_cp ? ` (${t.worst_cp}${spread})` : (spread ? ` (${spread.trim()})` : '');
                return ` High: $${formatPremium(context.raw)}/bbl${worstName}`;
              }
            }
          }
        },
        scales: {
          x: {
            grid: { display: false },
            ticks: {
              color: colors.textColor,
              font: { family: 'Inter', size: 11, weight: '700' }
            }
          },
          y: {
            grid: { color: colors.gridColor },
            ticks: {
              color: colors.mutedColor,
              font: { family: financialFontFamily(), size: 10 },
              callback: (v) => `$${Number(v).toFixed(2)}`
            }
          }
        }
      }
    });
  }

  /**
   * Visual 3: Latency vs Price Competitiveness (Scatter Plot)
   */
  function renderLatencyScatterChart(canvas, points) {
    if (!canvas || !window.Chart) return;
    if (chartInstances.latency) chartInstances.latency.destroy();

    if (canvas.getContext) {
      const ctx = canvas.getContext('2d');
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    }

    const colors = getThemeColors();
    if (!points || !points.length || !points.some(p => p.delta_bbg !== null)) return;

    const dataPoints = points.filter(p => p.delta_bbg !== null).map(p => ({
      x: p.x, // minutes from RFQ.T
      y: p.y, // delta vs BBG ($/bbl) or 0
      delta_bbg: p.delta_bbg,
      cp_name: p.cp_name,
      arrival_time: p.arrival_time,
      isda_category: p.isda_category,
      avg_premium: p.avg_premium,
    }));

    const ctx = canvas.getContext('2d');
    chartInstances.latency = new window.Chart(ctx, {
      type: 'scatter',
      data: {
        datasets: [{
          label: 'Counterparties',
          data: dataPoints,
          backgroundColor: dataPoints.map(p => (p.delta_bbg === null || p.y <= 0) ? colors.green : colors.amber),
          borderColor: colors.accent,
          borderWidth: 1.5,
          pointRadius: 6,
          pointHoverRadius: 9,
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: (context) => {
                const p = context.raw;
                const deltaStr = p.delta_bbg !== null
                  ? (p.y <= 0 ? `-$${Math.abs(p.y).toFixed(2)} Δ vs BBG` : `+$${p.y.toFixed(2)} Δ vs BBG`)
                  : `Avg: $${formatPremium(p.avg_premium)}/bbl (No BBG Mid)`;
                return ` ${p.cp_name} (${p.isda_category}): ${p.x}m (${p.arrival_time}) · ${deltaStr}`;
              }
            }
          }
        },
        scales: {
          x: {
            title: {
              display: true,
              text: 'Arrival Latency (Minutes from RFQ announcement)',
              color: colors.mutedColor,
              font: { family: 'Inter', size: 10, weight: '600' }
            },
            grid: { color: colors.gridColor },
            ticks: {
              color: colors.mutedColor,
              font: { family: financialFontFamily(), size: 10 },
              callback: (v) => `${v}m`
            }
          },
          y: {
            title: {
              display: true,
              text: 'Price Delta vs BBG Mid ($/bbl)',
              color: colors.mutedColor,
              font: { family: 'Inter', size: 10, weight: '600' }
            },
            grid: { color: colors.gridColor },
            ticks: {
              color: colors.mutedColor,
              font: { family: financialFontFamily(), size: 10 },
              callback: (v) => `$${Number(v) >= 0 ? '+' : ''}${Number(v).toFixed(2)}`
            }
          }
        }
      }
    });
  }

  /**
   * Visual 4: Listed panel response coverage (Stacked Bar).
   * Invitation/decline records are unavailable, so the second segment is
   * intentionally labelled "No approved response", not "Passed".
   */
  function renderPanelHealthChart(canvas, panelData) {
    if (!canvas || !window.Chart) return;
    if (chartInstances.panelHealth) chartInstances.panelHealth.destroy();

    if (canvas.getContext) {
      const ctx = canvas.getContext('2d');
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    }

    const colors = getThemeColors();
    if (!panelData) return;

    const ctx = canvas.getContext('2d');
    chartInstances.panelHealth = new window.Chart(ctx, {
      type: 'bar',
      data: {
        labels: ['RFQ Quoting Panel'],
        datasets: [
          {
            label: `Responded (${panelData.quoted_count} CPs)`,
            data: [panelData.quoted_count],
            backgroundColor: colors.green,
            borderRadius: 5,
            barThickness: 28,
          },
          {
            label: `No approved response (${panelData.no_response_count ?? panelData.passed_count} CPs)`,
            data: [panelData.no_response_count ?? panelData.passed_count],
            backgroundColor: colors.red,
            borderRadius: 5,
            barThickness: 28,
          }
        ]
      },
      options: {
        indexAxis: 'y',
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: {
            display: true,
            position: 'top',
            labels: {
              color: colors.textColor,
              boxWidth: 12,
              font: { family: 'Inter', size: 11, weight: '600' }
            }
          },
          tooltip: {
            callbacks: {
              afterBody: (context) => {
                const idx = context[0]?.datasetIndex;
                if (idx === 0) {
                  if (panelData.quoted_cps && panelData.quoted_cps.length) {
                    return `Active (${panelData.quoted_count}): ${panelData.quoted_cps.join(', ')}`;
                  }
                } else if (idx === 1) {
                  const noResponse = panelData.no_response_cps || panelData.passed_cps || [];
                  if (noResponse.length) {
                    return `No approved response (${noResponse.length}): ${noResponse.join(', ')}`;
                  }
                  return 'All listed panelists have approved responses';
                }
                return '';
              }
            }
          }
        },
        scales: {
          x: {
            stacked: true,
            max: panelData.total_panel,
            grid: { color: colors.gridColor },
            ticks: {
              color: colors.mutedColor,
              stepSize: 3,
              font: { family: financialFontFamily(), size: 10 },
              callback: (v) => `${v} CPs`
            }
          },
          y: {
            stacked: true,
            grid: { display: false },
            ticks: { display: false }
          }
        }
      }
    });
  }

  function destroyAllCharts() {
    Object.keys(chartInstances).forEach(k => {
      if (chartInstances[k]) {
        chartInstances[k].destroy();
        chartInstances[k] = null;
      }
    });
  }

  // Export public API
  global.RFQAnalytics = {
    computePackageLeaderboard,
    computeTenorDispersion,
    computeLatencyVsPrice,
    computePanelHealth,
    renderLeaderboardChart,
    renderTenorDispersionChart,
    renderLatencyScatterChart,
    renderPanelHealthChart,
    destroyAllCharts,
    formatPremium,
    formatDelta,
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = global.RFQAnalytics;
  }

})(typeof window !== 'undefined' ? window : (typeof global !== 'undefined' ? global : this));
