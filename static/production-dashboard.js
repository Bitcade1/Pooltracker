(() => {
    'use strict';
    const find = selector => document.querySelector(selector);
    const plot = find('#plot');
    const legend = [...document.querySelectorAll('[data-series]')];
    // Use the visible table order, since Flask can sort JSON object keys.
    const columns = legend.map(el => el.dataset.series);
    const intervals = [...document.querySelectorAll('[data-range]')];
    const dataFrom = doc => JSON.parse(doc.querySelector('#trend-data').textContent);
    let data = dataFrom(document);
    let range = 'monthly';
    let cursor = -1;
    let dates, series, keys, x, y, step;
    const fmt = n => n.toLocaleString('en-GB');

    function dateLabel(value, full = false) {
        const options = range === 'monthly'
            ? {month:'short', year:full ? 'numeric' : '2-digit'}
            : {day:'numeric', month:'short', year:full ? 'numeric' : undefined};
        return new Date(value + 'T12:00:00').toLocaleDateString('en-GB', options);
    }

    function svg(tag, attrs, label = '') {
        const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
        for (const [attr, value] of Object.entries(attrs)) el.setAttribute(attr, value);
        el.textContent = label;
        return el;
    }

    function inspect(index) {
        cursor = Math.min(dates.length - 1, Math.max(0, index));
        const output = find('#readout');
        const heading = document.createElement('b');
        heading.textContent = dateLabel(dates[cursor], true);
        output.replaceChildren(heading);
        const marker = plot.querySelector('g');
        marker.replaceChildren(svg('line', {x1:x(cursor), x2:x(cursor), y1:10, y2:y(0), stroke:'#839ab5', 'stroke-dasharray':'4 4'}));
        for (const key of keys) {
            const value = series[key][cursor];
            marker.append(svg('circle',{cx:x(cursor), cy:y(value), r:4, class:key, style:'fill:var(--color)', stroke:'#091420'}));
            const span = document.createElement('span');
            span.className = key;
            span.append(document.createElement('i'), data.labels[key] + ' ' + fmt(value));
            output.append(span);
        }
    }

    function draw() {
        const monthly = range === 'monthly';
        dates = monthly ? data.months : data.days.slice(-Number(range));
        series = monthly ? data.monthly : data.daily;
        if (!monthly) series = Object.fromEntries(Object.entries(series).map(([key,row]) => [key,row.slice(-dates.length)]));
        keys = legend.filter(el => el.getAttribute('aria-pressed') === 'true').map(el => el.dataset.series);
        const width = plot.clientWidth, bottom = plot.clientHeight - 36;
        const max = Math.max(1, ...keys.flatMap(key => series[key]));
        const unit = Math.pow(10, Math.floor(Math.log10(max / 4)));
        const tick = [1, 2, 2.5, 5, 10].find(n => n * unit >= max / 4) * unit;
        const left = 52, right = width - 28;
        step = (right - left) / Math.max(1, dates.length - 1);
        x = i => dates.length === 1 ? (left + right) / 2 : left + step * i;
        y = n => bottom - (bottom - 16) * n / (tick * 4);
        const chart = svg('svg', {'aria-hidden':'true'});
        for (let i = 0; i <= 4; i++) {
            const pos = y(i * tick);
            chart.append(svg('line', {x1:left, x2:right, y1:pos, y2:pos, stroke:'#2a3e54'}),
                         svg('text', {x:left - 9, y:pos + 4, 'text-anchor':'end'}, fmt(i * tick)));
        }
        const stride = Math.max(1, Math.ceil(62 / step));
        dates.forEach((date, i) => {
            if ((dates.length - 1 - i) % stride === 0) {
                chart.append(svg('text', {x:x(i), y:bottom + 23, 'text-anchor':'middle'}, dateLabel(date)));
            }
        });
        for (const key of keys) {
            const points = series[key].map((value,i) => x(i) + ',' + y(value)).join(' ');
            chart.append(svg('polyline', {points, class:key, fill:'none', style:'stroke:var(--color)',
                                          'stroke-width':2.5, 'stroke-linejoin':'round'}));
            if (step > 24) series[key].forEach((value,i) => chart.append(svg('circle',
                {cx:x(i), cy:y(value), r:3, class:key, style:'fill:var(--color)'})));
        }
        chart.append(svg('g', {}));
        plot.replaceChildren(chart);
        inspect(cursor < 0 ? dates.length - 1 : cursor);
        const rows = dates.map((d,i) => {
            const row = document.createElement('tr');
            const label = document.createElement('th');
            label.textContent = dateLabel(d, true);
            row.append(label);
            for (const key of columns) row.insertCell().textContent = fmt(series[key][i]);
            return row;
        });
        find('#figures tbody').replaceChildren(...rows);
    }

    function pick(event) {
        const index = Math.round((event.clientX - plot.getBoundingClientRect().left - x(0)) / step);
        if (index !== cursor) inspect(index);
    }
    plot.addEventListener('pointerdown', pick);
    plot.addEventListener('pointermove', pick);
    plot.addEventListener('keydown', event => {
        if (['ArrowLeft','ArrowRight'].includes(event.key)) {
            event.preventDefault();
            inspect(cursor + (event.key === 'ArrowRight' ? 1 : -1));
        }
    });
    legend.forEach(el => el.addEventListener('click', () => {
        const active = el.getAttribute('aria-pressed') === 'true';
        if (active && keys.length === 1) return;
        el.setAttribute('aria-pressed', String(!active));
        draw();
    }));
    intervals.forEach(el => el.addEventListener('click', () => {
        range = el.dataset.range;
        intervals.forEach(button => button.setAttribute('aria-pressed', String(el === button)));
        find('#range').hidden = range !== 'monthly';
        cursor = -1;
        draw();
    }));
    find('#download').addEventListener('click', () => {
        const rows = [['Date', ...columns.map(key => data.labels[key])]];
        dates.forEach((date, i) => rows.push([range === 'monthly' ? date.slice(0,7) : date,
            ...columns.map(key => series[key][i])]));
        const file = new Blob([rows.map(row => row.join(',')).join('\r\n')], {type:'text/csv;charset=utf-8'});
        const link = document.createElement('a');
        link.href = URL.createObjectURL(file);
        link.download = 'production-' + dates[0] + '-' + range + '.csv';
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    });
    new ResizeObserver(draw).observe(plot);
    draw();

    const screen = find('#screen');
    screen.hidden = !document.fullscreenEnabled;
    screen.addEventListener('click', () => document.fullscreenElement
        ? document.exitFullscreen() : document.documentElement.requestFullscreen());
    document.addEventListener('fullscreenchange', () => {
        screen.title = document.fullscreenElement ? 'Exit full screen' : 'Full screen';
        screen.setAttribute('aria-label', screen.title);
    });
    const live = find('#live');
    live.hidden = false;
    live.addEventListener('click', () => {
        live.setAttribute('aria-pressed', String(live.getAttribute('aria-pressed') !== 'true'));
        if (live.getAttribute('aria-pressed') === 'true') refresh();
    });
    let pending = false;
    async function refresh() {
        if (pending || document.hidden || live.getAttribute('aria-pressed') !== 'true') return;
        pending = true;
        const status = find('#status');
        try {
            const response = await fetch(location.href, {cache:'no-store', signal:AbortSignal.timeout(15000)});
            if (!response.ok || response.redirected) throw new Error();
            const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
            if (live.getAttribute('aria-pressed') !== 'true') return;
            data = dataFrom(doc);
            const focused = document.activeElement.closest('[data-area]');
            find('#metrics').replaceWith(doc.querySelector('#metrics'));
            if (focused) find('[data-area="' + focused.dataset.area + '"]').focus({preventScroll:true});
            find('#dates').textContent = doc.querySelector('#dates').textContent;
            status.textContent = doc.querySelector('#status').textContent;
            status.classList.remove('error');
            draw();
        } catch {
            status.textContent = 'Refresh failed. Showing saved figures.';
            status.classList.add('error');
        } finally {
            pending = false;
        }
    }
    setInterval(refresh, 60000);
    document.addEventListener('visibilitychange', refresh);
})();
