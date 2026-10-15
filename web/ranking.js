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
      return !isMissing(row.raw_avg_delta_bbg)
        ? row.raw_avg_delta_bbg
        : row.avg_delta_bbg;
    }
    if (mode === 'overall') {
      return !isMissing(row.raw_weighted_score) ? row.raw_weighted_score : row.weighted_score;
    }
    if (mode === 'best') {
      return !isMissing(row.raw_avg_delta_best)
        ? row.raw_avg_delta_best
        : row.avg_delta_best;
    }
    if (mode === 'responsiveness') return monthly
      ? (!isMissing(row.raw_avg_speed_minutes) ? row.raw_avg_speed_minutes : row.avg_speed_minutes)
      : row.responsiveness_sec;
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

    // Backend ranks compare the full Decimal aggregates, before JSON numbers or
    // display formatting can collapse distinct values into an apparent tie.
    var rankKey = {overall:'rank', bbg:'rank_bbg', best:'rank_best',
      wins:'rank_best_quotes', responsiveness:'rank_resp'}[mode];
    if (rankKey && !isMissing(a[rankKey]) && !isMissing(b[rankKey])) {
      var rankDifference = Number(a[rankKey]) - Number(b[rankKey]);
      if (Number.isFinite(rankDifference) && rankDifference) return rankDifference;
    }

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
    var selectedMode = mode || 'overall';
    var sorted = sortByMetric(rows, selectedMode, monthly);
    var ranks = {};
    var backendRankKey = {
      overall: 'rank',
      bbg: 'rank_bbg',
      best: 'rank_best',
      wins: 'rank_best_quotes',
      responsiveness: 'rank_resp'
    }[selectedMode];
    var getBackendRank = function(row) {
      if (!backendRankKey) return null;
      if (!isMissing(row[backendRankKey])) return Number(row[backendRankKey]);
      if (selectedMode === 'wins' && !isMissing(row.rank_wins)) return Number(row.rank_wins);
      return null;
    };
    if (backendRankKey && sorted.some(function (row) { return getBackendRank(row) !== null; })) {
      sorted.forEach(function (row) {
        var rankVal = getBackendRank(row);
        ranks[row.cp_name] = isInactive(row, Boolean(monthly)) || rankVal === null
          ? null
          : rankVal;
      });
      return ranks;
    }

    var previousValue = null;
    var previousRank = null;
    sorted.forEach(function (row, index) {
      var value = metricValue(row, selectedMode, Boolean(monthly));
      if (isInactive(row, Boolean(monthly)) || isMissing(value)) {
        ranks[row.cp_name] = null;
        return;
      }
      var numericValue = Number(value);
      var rank = previousRank !== null && numericValue === previousValue
        ? previousRank
        : index + 1;
      ranks[row.cp_name] = rank;
      previousValue = numericValue;
      previousRank = rank;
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
    var mode = dimensionMetricMode(dimension);
    if (mode !== 'rfqs') return rankByMetric(rows, mode, true);

    var sorted = sortByDimension(rows, dimension);
    var ranks = {};
    var previousValue = null;
    var previousRank = null;
    sorted.forEach(function (row, index) {
      if (isInactive(row, true)) {
        ranks[row.cp_name] = null;
        return;
      }
      var value = Number(row.total_quotes || 0);
      var rank = previousRank !== null && value === previousValue
        ? previousRank
        : index + 1;
      ranks[row.cp_name] = rank;
      previousValue = value;
      previousRank = rank;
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
