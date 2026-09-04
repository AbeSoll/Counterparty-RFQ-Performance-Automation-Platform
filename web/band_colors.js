(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.RFQBandColors = factory();
  }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var BAND_CLASSES = {
    '-5': 'band-5',
    '-6': 'band-6',
    '-7': 'band-7',
    '-8': 'band-8',
    '-9': 'band-9',
    '-10': 'band-10'
  };

  function className(band) {
    return BAND_CLASSES[String(band)] || '';
  }

  return { className: className };
}));
