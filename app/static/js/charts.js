// Thin Chart.js wrappers following the house chart spec:
// bars <= 24px, 4px rounded data-end, hairline solid gridlines, text in ink tokens, fixed categorical order.
(function () {
  const INK = '#18212d', INK2 = '#52514e', MUTED = '#898781', GRID = '#e1e0d9', AXIS = '#c3c2b7';
  const SERIES = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#4a3aa7', '#e34948'];

  function inr(v) {
    const a = Math.abs(v), s = v < 0 ? '-' : '';
    if (a >= 1e7) return s + '₹' + (a / 1e7).toFixed(a >= 1e8 ? 0 : 1) + ' Cr';
    if (a >= 1e5) return s + '₹' + (a / 1e5).toFixed(a >= 1e6 ? 0 : 1) + ' L';
    if (a >= 1e3) return s + '₹' + (a / 1e3).toFixed(a >= 1e4 ? 0 : 1) + 'K';
    return s + '₹' + Math.round(a);
  }
  function inrFull(v) { return '₹' + Number(v).toLocaleString('en-IN', {minimumFractionDigits: 2, maximumFractionDigits: 2}); }

  if (window.Chart) {
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    Chart.defaults.font.size = 12;
    Chart.defaults.color = INK2;
    Chart.defaults.plugins.tooltip.backgroundColor = '#10233a';
    Chart.defaults.plugins.tooltip.padding = 9;
    Chart.defaults.plugins.tooltip.cornerRadius = 6;
    Chart.defaults.animation.duration = 250;
  }

  function base(opts, horizontal) {
    const money = opts.money !== false;
    const valueAxis = {
      beginAtZero: true,
      grid: {color: GRID, lineWidth: 1, drawTicks: false},
      border: {display: false},
      ticks: {color: MUTED, padding: 6, callback: (v) => money ? inr(v) : Number(v).toLocaleString('en-IN'), maxTicksLimit: 6},
    };
    const catAxis = {grid: {display: false}, border: {color: AXIS}, ticks: {color: INK2, autoSkip: true}};
    return {
      responsive: true, maintainAspectRatio: false,
      indexAxis: horizontal ? 'y' : 'x',
      interaction: {mode: 'index', intersect: false, axis: horizontal ? 'y' : 'x'},  // v1.9.9: sideways bars pick the bar level with the mouse
      scales: horizontal ? {x: valueAxis, y: catAxis} : {x: catAxis, y: valueAxis},
      plugins: {
        legend: {display: !!opts.legend, labels: {color: INK, boxWidth: 10, boxHeight: 10}},
        tooltip: {callbacks: {label: (c) => `${c.dataset.label}: ${money ? inrFull(c.parsed[horizontal ? 'x' : 'y']) : Number(c.parsed[horizontal ? 'x' : 'y']).toLocaleString('en-IN')}`}},
      },
    };
  }

  function mk(id, labels, datasets, opts, horizontal) {
    const el = document.getElementById(id);
    if (!el || !window.Chart) return;
    if (!labels.length) {
      el.parentElement.innerHTML = '<div class="empty">No data for the selected filter</div>';
      return;
    }
    // v1.9.9: dashboard charts on a phone - names go on a line above each bar (horizontal) or are shortened
    // (vertical), so the bars get the width; a tap still shows the full name and amount
    const compact = !!el.closest('.dash-group') && window.matchMedia('(max-width: 640px)').matches;
    datasets.forEach((ds, i) => {
      ds.backgroundColor = ds.backgroundColor || SERIES[i];
      ds.borderRadius = 4;
      ds.borderSkipped = 'start';
      ds.maxBarThickness = compact && horizontal ? 22 : 24;
      ds.categoryPercentage = compact && horizontal ? 0.85 : 0.7;
      ds.barPercentage = datasets.length > 1 ? 0.9 : 0.8;
    });
    const options = base(opts || {}, horizontal), plugins = [];
    if (compact) {
      const cat = horizontal ? options.scales.y : options.scales.x, val = horizontal ? options.scales.x : options.scales.y;
      val.ticks.maxTicksLimit = 4;
      if (horizontal) {
        cat.ticks.display = false;
        // the name goes inside its bar (white); a bar too short for it gets the name just after its end
        plugins.push({id: 'namesInBars', afterDatasetsDraw(chart) {
          const ctx = chart.ctx, right = chart.chartArea.right, meta = chart.getDatasetMeta(0);
          ctx.save();
          ctx.font = '600 11.5px ' + Chart.defaults.font.family;
          ctx.textBaseline = 'middle';
          meta.data.forEach((bar, i) => {
            let name = String(chart.data.labels[i]);
            const start = Math.min(bar.base, bar.x), end = Math.max(bar.base, bar.x);
            if (ctx.measureText(name).width + 12 <= end - start) {
              ctx.fillStyle = '#fff';
              ctx.fillText(name, start + 6, bar.y);
              return;
            }
            const room = right - end - 6;
            while (name.length > 3 && ctx.measureText(name).width > room) name = name.slice(0, -2) + '…';
            ctx.fillStyle = INK;
            ctx.fillText(name, end + 5, bar.y);
          });
          ctx.restore();
        }});
      } else {
        cat.ticks.font = {size: 11};
        cat.ticks.callback = function (v) { const l = String(this.getLabelForValue(v)); return l.length > 10 ? l.slice(0, 9) + '…' : l; };
      }
    }
    return new Chart(el, {type: 'bar', data: {labels, datasets}, options, plugins});
  }

  window.CT = {
    bar: (id, labels, ds, opts) => mk(id, labels, ds, opts, false),
    hbar: (id, labels, ds, opts) => mk(id, labels, ds, opts, true),
    inr, inrFull, SERIES,
  };
})();
