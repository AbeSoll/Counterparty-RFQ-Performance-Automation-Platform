(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.RFQRanking = api;
  }
}(typeof self !== 'undefined' ? self : this, function () {
  function metricValue(row, mode, monthly) {
    if (mode === 'wins') return Number(monthly ? row.best_quote_count : row.win_count) || 0;
    if (mode === 'bbg') {
      return monthly && !isMissing(row.raw_avg_delta_bbg)
        ? row.raw_avg_delta_bbg
        : row.avg_delta_bbg;
    }
    if (mode === 'overall') {
      return !isMissing(row.raw_weighted_score) ? row.raw_weighted_score : row.weighted_score;
    }
    if (mode === 'best') {
      return monthly && !isMissing(row.raw_avg_delta_best)
        ? row.raw_avg_delta_best
        : row.avg_delta_best;
    }
    if (mode === 'responsiveness') return monthly ? row.avg_speed_minutes : row.responsiveness_sec;
    if (mode === 'coverage') return row.coverage_pct;
    return row.rank;
  }

  function isMissing(value) {
    return value === null || value === undefined || value === '-';
  }

  function isInactive(row, monthly) {
    return monthly ? row.has_activity === false : row.rank === '-';
  }

  function compareByMetric(a, b, mode, monthly) {
    var aInactive = isInactive(a, monthly);
    var bInactive = isInactive(b, monthly);
    if (aInactive !== bInactive) return aInactive ? 1 : -1;

    var aValue = metricValue(a, mode, monthly);
    var bValue = metricValue(b, mode, monthly);
    var aMissing = isMissing(aValue);
    var bMissing = isMissing(bValue);
    if (aMissing !== bMissing) return aMissing ? 1 : -1;
    if (aMissing && bMissing) return String(a.cp_name).localeCompare(String(b.cp_name));

    var descending = mode === 'wins' || mode === 'coverage';
    var difference = descending
      ? Number(bValue) - Number(aValue)
      : Number(aValue) - Number(bValue);
    return difference || String(a.cp_name).localeCompare(String(b.cp_name));
  }

  function sortByMetric(rows, mode, monthly) {
    var selectedMode = mode || 'overall';
    return (rows || []).slice().sort(function (a, b) {
      return compareByMetric(a, b, selectedMode, Boolean(monthly));
    });
  }

  function rankByMetric(rows, mode, monthly) {
    var sorted = sortByMetric(rows, mode, monthly);
    var ranks = {};
    if ((mode || 'overall') === 'overall') {
      sorted.forEach(function (row) {
        ranks[row.cp_name] = isInactive(row, Boolean(monthly)) || isMissing(row.rank)
          ? null
          : Number(row.rank);
      });
      return ranks;
    }
    var nextRank = 1;
    sorted.forEach(function (row) {
      if (isInactive(row, Boolean(monthly))) {
        ranks[row.cp_name] = null;
        return;
      }
      ranks[row.cp_name] = nextRank;
      nextRank += 1;
    });
    return ranks;
  }

  function quoteWeightedAverage(rows, rawKey, fallbackKey) {
    var observations = (rows || []).map(function (row) {
      var value = !isMissing(row[rawKey]) ? row[rawKey] : row[fallbackKey];
      return { value: value, weight: Number(row.quote_count) };
    }).filter(function (observation) {
      return observation.weight > 0 && !isMissing(observation.value);
    });
    var weight = observations.reduce(function (sum, observation) {
      return sum + observation.weight;
    }, 0);
    return weight ? observations.reduce(function (sum, observation) {
      return sum + Number(observation.value) * observation.weight;
    }, 0) / weight : null;
  }

  function dimensionMetricMode(dimension) {
    if (dimension === 'resp') return 'responsiveness';
    if (dimension === 'rfqs') return 'rfqs';
    return dimension || 'bbg';
  }

  function compareByDimension(a, b, dimension) {
    var mode = dimensionMetricMode(dimension);
    if (mode === 'rfqs') {
      var aInactive = isInactive(a, true);
      var bInactive = isInactive(b, true);
      if (aInactive !== bInactive) return aInactive ? 1 : -1;
      var difference = Number(b.total_quotes || 0) - Number(a.total_quotes || 0);
      return difference || String(a.cp_name).localeCompare(String(b.cp_name));
    }
    return compareByMetric(a, b, mode, true);
  }

  function sortByDimension(rows, dimension) {
    return (rows || []).slice().sort(function (a, b) {
      return compareByDimension(a, b, dimension);
    });
  }

  function rankByDimension(rows, dimension) {
    var sorted = sortByDimension(rows, dimension);
    var ranks = {};
    var nextRank = 1;
    sorted.forEach(function (row) {
      if (isInactive(row, true)) {
        ranks[row.cp_name] = null;
        return;
      }
      ranks[row.cp_name] = nextRank;
      nextRank += 1;
    });
    return ranks;
  }

  return {
    compareByMetric: compareByMetric,
    sortByMetric: sortByMetric,
    rankByMetric: rankByMetric,
    quoteWeightedAverage: quoteWeightedAverage,
    compareByDimension: compareByDimension,
    sortByDimension: sortByDimension,
    rankByDimension: rankByDimension
  };
}));
