(() => {
  const form = document.getElementById('signals-filter-form');
  const calendar = document.querySelector('[data-signal-calendar]');
  const map = document.querySelector('[data-signals-map]');
  if (!form) return;

  const profileInput = form.querySelector('[name="profile_id"]');
  const monthKey = date => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`;
  let insightsCacheKey = '';
  let insightsCachePromise;
  const insightsUrl = month => {
    const url = new URL(calendar?.dataset.apiUrl || map?.dataset.apiUrl || '/api/signals/insights', location.href);
    url.searchParams.set('profile_id', profileInput?.value || '0');
    url.searchParams.set('month', month);
    url.searchParams.set('stage', form.querySelector('[name="stage"]')?.value || 'active');
    url.searchParams.set('match_type', form.querySelector('[name="match_type"]')?.value || 'all');
    return url;
  };
  const loadInsights = month => {
    const key = `${profileInput?.value || '0'}:${month}`;
    if (key !== insightsCacheKey) {
      insightsCacheKey = key;
      insightsCachePromise = fetch(insightsUrl(month), { credentials: 'same-origin' }).then(response => {
        if (!response.ok) throw new Error('signal insights unavailable');
        return response.json();
      });
      insightsCachePromise = insightsCachePromise.catch(error => {
        if (insightsCacheKey === key) insightsCacheKey = '';
        throw error;
      });
    }
    return insightsCachePromise;
  };

  if (calendar) {
    const monthLabel = calendar.querySelector('[data-calendar-month]');
    const daysGrid = calendar.querySelector('[data-calendar-days]');
    const dateFrom = form.querySelector(`[name="${calendar.dataset.dateFrom}"]`);
    const dateTo = form.querySelector(`[name="${calendar.dataset.dateTo}"]`);
    const monthNames = new Intl.DateTimeFormat('el-GR', { month: 'long', year: 'numeric' });
    let shownMonth = new Date(new Date().getFullYear(), new Date().getMonth(), 1);
    const dayKey = day => `${monthKey(shownMonth)}-${String(day).padStart(2, '0')}`;

    function render(counts = {}) {
      monthLabel.textContent = monthNames.format(shownMonth);
      daysGrid.replaceChildren();
      const offset = (new Date(shownMonth.getFullYear(), shownMonth.getMonth(), 1).getDay() + 6) % 7;
      const totalDays = new Date(shownMonth.getFullYear(), shownMonth.getMonth() + 1, 0).getDate();
      for (let i = 0; i < offset; i++) daysGrid.appendChild(document.createElement('span'));
      for (let day = 1; day <= totalDays; day++) {
        const key = dayKey(day);
        const count = Number(counts[key] || 0);
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'deadline-calendar-day';
        if (count) button.classList.add('has-deadlines');
        if (dateFrom.value === key || dateTo.value === key) button.classList.add('selected');
        button.title = `${count} σήματα με εκτιμώμενη ημερομηνία ανάγκης`;
        button.setAttribute('aria-label', `${day} ${monthNames.format(shownMonth)} — ${count} πρώιμα σήματα`);
        const number = document.createElement('span');
        number.textContent = String(day);
        button.appendChild(number);
        if (count) {
          const badge = document.createElement('small');
          badge.textContent = String(count);
          button.appendChild(badge);
        }
        button.addEventListener('click', () => {
          dateFrom.value = key;
          dateTo.value = key;
          dateFrom.dispatchEvent(new Event('change', { bubbles: true }));
          dateTo.dispatchEvent(new Event('change', { bubbles: true }));
        });
        daysGrid.appendChild(button);
      }
    }

    async function loadCalendar() {
      render();
      try {
        const payload = await loadInsights(monthKey(shownMonth));
        render(payload.date_counts || {});
      } catch (error) {
        if (error.name !== 'AbortError') render();
      }
    }

    calendar.querySelector('[data-calendar-prev]').addEventListener('click', () => {
      shownMonth = new Date(shownMonth.getFullYear(), shownMonth.getMonth() - 1, 1);
      loadCalendar();
    });
    calendar.querySelector('[data-calendar-next]').addEventListener('click', () => {
      shownMonth = new Date(shownMonth.getFullYear(), shownMonth.getMonth() + 1, 1);
      loadCalendar();
    });
    profileInput?.addEventListener('change', loadCalendar);
    form.querySelector('[name="match_type"]')?.addEventListener('change', loadCalendar);
    loadCalendar();
  }

  if (map) {
    const svg = map.querySelector('[data-map-svg]');
    const status = map.querySelector('[data-map-status]');
    const toggle = document.querySelector('[data-signals-map-toggle]');
    const toggleState = toggle?.querySelector('[data-map-toggle-state]');
    const nutsInputs = Array.from(form.querySelectorAll('input[name="nuts_code"]'));
    const codeOf = input => input.value.split(' —')[0].trim().toUpperCase();
    let mapCounts = {};
    let mapLoaded = false;

    function updateMapSelection() {
      svg.querySelectorAll('[data-nuts-code]').forEach(path => {
        const selected = nutsInputs.some(input => input.checked && (codeOf(input).startsWith(path.dataset.nutsCode) || path.dataset.nutsCode.startsWith(codeOf(input))));
        path.classList.toggle('selected', selected);
        path.setAttribute('aria-pressed', String(selected));
      });
    }

    async function loadCounts() {
      try {
        const payload = await loadInsights(monthKey(new Date()));
        mapCounts = payload.region_counts || {};
      } catch (_error) {
        mapCounts = {};
      }
      svg.querySelectorAll('[data-nuts-code]').forEach(path => {
        const code = path.dataset.nutsCode;
        const count = Object.entries(mapCounts).reduce(
          (sum, [nuts, value]) => sum + (nuts.startsWith(code) ? Number(value) : 0), 0,
        );
        path.dataset.count = String(count);
        path.dataset.countTier = count >= 10 ? 'high' : count >= 3 ? 'medium' : count ? 'low' : 'none';
        const title = path.querySelector('title');
        if (title) title.textContent = `${code} · ${count} πρώιμα σήματα`;
      });
      updateMapSelection();
    }

    function drawMap(data) {
      const features = data.features || [];
      const coordinates = [];
      const visit = value => {
        if (Array.isArray(value) && typeof value[0] === 'number' && typeof value[1] === 'number') coordinates.push(value);
        else if (Array.isArray(value)) value.forEach(visit);
      };
      features.forEach(feature => visit(feature.geometry?.coordinates || []));
      if (!coordinates.length) throw new Error('empty region map');
      const midLat = (Math.min(...coordinates.map(point => point[1])) + Math.max(...coordinates.map(point => point[1]))) / 2 * Math.PI / 180;
      const project = ([lon, lat]) => [lon * Math.cos(midLat), -lat];
      const points = coordinates.map(project);
      const minX = Math.min(...points.map(point => point[0]));
      const maxX = Math.max(...points.map(point => point[0]));
      const minY = Math.min(...points.map(point => point[1]));
      const maxY = Math.max(...points.map(point => point[1]));
      const pad = 18, width = 460, height = 490;
      const scale = Math.min((width - pad * 2) / (maxX - minX), (height - pad * 2) / (maxY - minY));
      const xy = point => {
        const [x, y] = project(point);
        return [pad + (x - minX) * scale + (width - pad * 2 - (maxX - minX) * scale) / 2,
          pad + (y - minY) * scale + (height - pad * 2 - (maxY - minY) * scale) / 2];
      };
      svg.replaceChildren();
      features.forEach(feature => {
        const code = feature.properties?.NUTS_ID;
        if (!code) return;
        const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        const polygons = feature.geometry.type === 'Polygon' ? [feature.geometry.coordinates] : feature.geometry.coordinates;
        const shape = polygons.map(polygon => polygon.map(ring => ring.map((point, index) => {
          const [x, y] = xy(point);
          return `${index ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`;
        }).join(' ') + ' Z').join(' ')).join(' ');
        path.setAttribute('d', shape);
        path.setAttribute('class', 'nuts-map-region');
        path.dataset.nutsCode = code;
        path.setAttribute('tabindex', '0');
        path.setAttribute('role', 'button');
        path.setAttribute('aria-pressed', 'false');
        const title = document.createElementNS('http://www.w3.org/2000/svg', 'title');
        title.textContent = code;
        path.appendChild(title);
        const activate = () => {
          const direct = nutsInputs.find(input => codeOf(input) === code);
          if (!direct) return;
          const broader = nutsInputs.find(input => input.checked && codeOf(input).length < code.length && code.startsWith(codeOf(input)));
          if (broader) return;
          const checked = !direct.checked;
          nutsInputs.filter(input => input.checked && codeOf(input).startsWith(code)).forEach(input => {
            input.checked = false;
            input.dispatchEvent(new Event('change', { bubbles: true }));
          });
          direct.checked = checked;
          direct.dispatchEvent(new Event('change', { bubbles: true }));
          updateMapSelection();
          if (status) status.textContent = `${code} · ${path.dataset.count || 0} πρώιμα σήματα`;
        };
        path.addEventListener('click', activate);
        path.addEventListener('pointerenter', () => {
          if (status) status.textContent = `${code} · ${path.dataset.count || 0} πρώιμα σήματα`;
        });
        path.addEventListener('keydown', event => {
          if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); activate(); }
        });
        svg.appendChild(path);
      });
      mapLoaded = true;
      updateMapSelection();
    }

    async function loadMap() {
      if (mapLoaded) return;
      if (status) status.textContent = 'Φόρτωση χάρτη…';
      try {
        const response = await fetch(map.dataset.geojsonUrl, { credentials: 'same-origin' });
        if (!response.ok) throw new Error('region map unavailable');
        drawMap(await response.json());
        if (status) status.textContent = '';
        await loadCounts();
      } catch (_error) {
        if (status) status.textContent = 'Ο χάρτης δεν είναι διαθέσιμος.';
      }
    }

    if (sessionStorage.getItem('signals-map-visible') === '0') {
      map.hidden = true;
      toggle?.setAttribute('aria-expanded', 'false');
      if (toggleState) toggleState.textContent = 'Κρυφός';
    }
    toggle?.addEventListener('click', () => {
      const open = map.hidden;
      map.hidden = !open;
      sessionStorage.setItem('signals-map-visible', open ? '1' : '0');
      toggle.setAttribute('aria-expanded', String(open));
      if (toggleState) toggleState.textContent = open ? 'Εμφανής' : 'Κρυφός';
      if (open) loadMap();
    });
    nutsInputs.forEach(input => input.addEventListener('change', updateMapSelection));
    profileInput?.addEventListener('change', loadCounts);
    form.querySelector('[name="match_type"]')?.addEventListener('change', loadCounts);
    if (!map.hidden) loadMap();
  }
})();
