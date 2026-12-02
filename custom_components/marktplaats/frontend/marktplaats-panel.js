// Marktplaats-scherm voor Home Assistant (zijbalk). Praat alleen met /api/marktplaats/* van
// Home Assistant; die geeft het door aan de zoekdienst (add-on), met het profiel van de gebruiker.
// Kleuren komen uit het thema van de gebruiker (CSS-variabelen van Home Assistant).
// Alles van marktplaats.nl is onbetrouwbaar: alleen textContent, alleen https-links en -plaatjes.

const REFRESH_MS = 30000;
const SORTS = [['newest', 'Nieuwste'], ['price_asc', 'Prijs: laag → hoog'], ['price_desc', 'Prijs: hoog → laag']];
const STATUS_TEXT = {
  blocked: 'geblokkeerd door Marktplaats', server: 'serverfout bij Marktplaats',
  bad_response: 'onverwacht antwoord', network: 'geen verbinding',
};

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else if (['checked', 'disabled', 'selected', 'value', 'hidden'].includes(key)) el[key] = value;
    else el.setAttribute(key, value === true ? '' : value);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const safeUrl = (url) => (typeof url === 'string' && /^https:\/\//i.test(url) ? url : null);
const cap = (n) => (n > 99 ? '99+' : String(n));
const euro = (n) => `€${n}`;
const money = (n) => `€ ${Number(n).toLocaleString('nl-NL', { maximumFractionDigits: 2 })}`;
const shortDate = (d) => (d && /^\d{4}-\d\d-\d\d/.test(d) ? `${d.slice(8, 10)}-${d.slice(5, 7)}` : '');
const time = (iso) => (iso ? new Date(iso).toLocaleTimeString('nl-NL', { hour: '2-digit', minute: '2-digit' }) : '');
function ago(iso) {
  if (!iso) return '';
  const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (m < 1) return 'zojuist';
  if (m < 60) return `${m} min geleden`;
  if (m < 1440) return `${Math.round(m / 60)} u geleden`;
  return `${Math.round(m / 1440)} d geleden`;
}
function store(key, value) {
  try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch { /* geen opslag */ }
  return null;
}
const title = (s) => s.query || (s.filters_label || 'Zoekopdracht').split(' · ')[0];
function describe(s) {
  const parts = [];
  if (s.filters_label) parts.push(s.filters_label);
  if (s.exclude.length) parts.push('−' + s.exclude.join(' −'));
  if (s.price_min != null && s.price_max != null) parts.push(`${euro(s.price_min)}–${euro(s.price_max)}`);
  else if (s.price_min != null) parts.push(`vanaf ${euro(s.price_min)}`);
  else if (s.price_max != null) parts.push(`tot ${euro(s.price_max)}`);
  parts.push(s.all_nl ? 'heel NL' : `${s.distance_km} km`);
  parts.push(`elke ${s.interval_minutes} min`);
  return parts.join(' · ');
}

const CSS = `
:host { display:block; height:100vh; height:100dvh; overflow:hidden; background:var(--primary-background-color); color:var(--primary-text-color);
  font-family:var(--paper-font-body1_-_font-family, Roboto, sans-serif); font-size:14px; }
* { box-sizing:border-box; }
.app { display:flex; flex-direction:column; height:100%; overflow:hidden; }
.toolbar { flex:none; display:flex; align-items:center; gap:8px; height:56px; padding:0 8px 0 4px;
  background:var(--app-header-background-color, var(--primary-color)); color:var(--app-header-text-color, var(--text-primary-color));
  border-bottom:var(--app-header-border-bottom, none); }
.toolbar .title { flex:1; font-size:20px; margin-left:8px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.toolbar button { background:none; border:none; color:inherit; font:inherit; cursor:pointer; padding:8px; border-radius:6px; }
.main { flex:1; min-height:0; display:flex; }
.pane { display:flex; flex-direction:column; min-height:0; min-width:0; }
.list-pane { width:340px; flex:none; border-right:1px solid var(--divider-color); }
.result-pane { flex:1; }
.narrow .list-pane { width:100%; border-right:none; }
/* Telefoon: niet zelf scrollen maar de pagina laten scrollen (wie dat ook doet in Home Assistant),
   met titelbalk en kop plakkend bovenaan. Daardoor scrollen alleen de advertenties. */
:host([narrow]) { height:auto; overflow:visible; min-height:100%; }
.narrow { height:auto; overflow:visible; }
.narrow .main, .narrow .pane, .narrow .scroll { display:block; overflow:visible; min-height:0; }
.narrow.viewing .list-pane, .narrow:not(.viewing) .result-pane { display:none; }
.narrow .toolbar { position:sticky; top:0; z-index:3; }
.narrow .head { position:sticky; top:56px; z-index:2; }
.narrow.viewing .list-pane, .narrow:not(.viewing) .result-pane { display:none; }
.head { flex:none; padding:8px 12px; border-bottom:1px solid var(--divider-color); background:var(--primary-background-color); }
.scroll { flex:1; min-height:0; overflow-y:auto; overscroll-behavior:contain; -webkit-overflow-scrolling:touch; }
.tabs { display:flex; gap:6px; align-items:center; flex-wrap:wrap; }
.tab { border:1px solid var(--divider-color); background:var(--card-background-color); color:var(--primary-text-color);
  border-radius:16px; padding:6px 12px; font:inherit; cursor:pointer; display:inline-flex; align-items:center; gap:6px; }
.tab.on { background:var(--primary-color); color:var(--text-primary-color); border-color:var(--primary-color); }
.tab.new { margin-left:auto; }
.badge { background:var(--accent-color, var(--primary-color)); color:var(--text-accent-color, var(--text-primary-color));
  border-radius:10px; padding:0 6px; font-size:12px; line-height:18px; min-width:18px; text-align:center; }
ul { list-style:none; margin:0; padding:0; }
li.search { padding:10px 12px; border-bottom:1px solid var(--divider-color); cursor:pointer; }
li.search.sel { background:var(--secondary-background-color); }
li.search.off .q { color:var(--secondary-text-color); }
.row1 { display:flex; align-items:center; gap:8px; }
.q { flex:1; font-weight:500; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.meta { color:var(--secondary-text-color); font-size:12px; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.warn { color:var(--warning-color, #c77700); }
.bell:not(.on) { opacity:.45; }
.ghost { background:none; border:none; color:var(--secondary-text-color); cursor:pointer; font-size:16px; padding:2px 6px; }
h2 { font-size:17px; margin:0; font-weight:500; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.hint { color:var(--secondary-text-color); font-size:12px; }
.headrow { display:flex; align-items:center; gap:8px; margin-top:6px; flex-wrap:wrap; }
.back { margin-bottom:4px; }
button.btn, select { font:inherit; color:var(--primary-text-color); background:var(--card-background-color);
  border:1px solid var(--divider-color); border-radius:6px; padding:6px 10px; cursor:pointer; }
button.primary { background:var(--primary-color); color:var(--text-primary-color); border-color:var(--primary-color); }
button.danger { color:var(--error-color); }
.card { display:flex; gap:10px; padding:8px 12px; border-bottom:1px solid var(--divider-color); align-items:flex-start; }
.card.new { background:var(--secondary-background-color); }
.thumb, .noimg { width:84px; height:84px; flex:none; border-radius:6px; object-fit:cover; background:var(--secondary-background-color); }
.noimg { display:flex; align-items:center; justify-content:center; color:var(--secondary-text-color); font-size:11px; }
.body { flex:1; min-width:0; }
.body a { color:inherit; text-decoration:none; }
.ctitle { font-weight:500; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
.price { color:var(--primary-color); font-weight:500; margin-top:2px; }
.price .was { color:var(--secondary-text-color); font-weight:400; text-decoration:line-through; margin-left:6px; }
.price .drop { color:var(--success-color, #43a047); font-weight:500; margin-left:6px; font-size:12px; }
.details { font-size:12px; margin-top:2px; }
.sub { color:var(--secondary-text-color); font-size:12px; margin-top:2px; }
.acts { display:flex; flex-direction:column; gap:4px; }
.acts button { font-size:18px; background:none; border:none; cursor:pointer; color:var(--secondary-text-color); padding:4px; }
.acts button.on { color:var(--error-color); }
.dot { display:inline-block; width:8px; height:8px; border-radius:50%; background:var(--accent-color, var(--primary-color)); margin-right:6px; vertical-align:middle; }
.pulse { display:inline-block; width:9px; height:9px; border-radius:50%; background:var(--accent-color, var(--primary-color)); flex:none; }
.pulse.live { animation:pulse 2.4s ease-in-out infinite; }
.pulse.new { animation:pulse .7s ease-in-out infinite; }
.pulse.paused { background:var(--disabled-text-color, #999); }
@keyframes pulse { 0%,100% { opacity:1; transform:scale(1); } 50% { opacity:.35; transform:scale(.7); } }
.empty { padding:24px 12px; color:var(--secondary-text-color); text-align:center; }
.status { font-size:12px; opacity:.85; white-space:nowrap; }
.overlay { position:fixed; inset:0; background:rgba(0,0,0,.45); display:flex; align-items:center; justify-content:center; z-index:10; padding:12px; }
.dialog { background:var(--card-background-color); color:var(--primary-text-color); border-radius:12px; padding:16px;
  width:100%; max-width:420px; max-height:90vh; overflow-y:auto; box-shadow:0 8px 24px rgba(0,0,0,.3); }
.dialog h3 { margin:0 0 12px; font-weight:500; }
.field { display:flex; flex-direction:column; gap:4px; margin-bottom:10px; flex:1; }
.field label { font-size:12px; color:var(--secondary-text-color); }
.dialog input[type=text], .dialog input[type=number], .dialog input[type=email] { font:inherit; padding:8px; border-radius:6px;
  border:1px solid var(--divider-color); background:var(--primary-background-color); color:var(--primary-text-color); width:100%; }
.dialog input:disabled { opacity:.5; }
.two { display:flex; gap:10px; align-items:flex-end; }
.check { display:flex; align-items:center; gap:6px; margin-bottom:10px; }
.actions { display:flex; gap:8px; justify-content:flex-end; margin-top:8px; }
.actions .left { margin-right:auto; }
.err { color:var(--error-color); font-size:13px; min-height:1em; }
`;

class MarktplaatsPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this.state = {
      me: null, config: null, status: null, searches: [], results: [],
      tab: 'focus', selected: null, loading: false, error: null,
      sort: SORTS.some(([v]) => v === store('mp_sort')) ? store('mp_sort') : 'newest',
    };
    this._started = false;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._started && this.isConnected) this._start();
  }
  set narrow(narrow) { this._narrow = narrow; this.toggleAttribute('narrow', !!narrow); if (this._root) this.render(); }

  connectedCallback() {
    if (this._hass && !this._started) this._start();
    this._timer = setInterval(() => { if (!document.hidden) this.refresh(); }, REFRESH_MS);
    this._onVisible = () => { if (!document.hidden) this.refresh(); };
    document.addEventListener('visibilitychange', this._onVisible);
    // Terug (Android-swipe of browserknop) vanuit de resultaten: eerst terug naar de lijst.
    this._onPop = () => { if (this._pushed && !history.state?.mpView) { this._pushed = false; this.closeView(); } };
    window.addEventListener('popstate', this._onPop);
  }
  disconnectedCallback() {
    clearInterval(this._timer);
    document.removeEventListener('visibilitychange', this._onVisible);
    window.removeEventListener('popstate', this._onPop);
  }

  // Resultaten sluiten en terug naar de lijst met zoekopdrachten.
  closeView() {
    const st = this.state;
    this.leave();
    Object.assign(st, { selected: null, results: [], tab: st.tab === 'favs' ? 'focus' : st.tab });
    this.render();
  }

  async api(method, path, body) {
    try {
      return await this._hass.callApi(method, `marktplaats/${path}`, body);
    } catch (err) {
      const msg = err?.body?.error || err?.body?.message || err?.error || err?.message || 'Er ging iets mis.';
      const e = new Error(typeof msg === 'string' ? msg : 'Er ging iets mis.');
      e.status = err?.status_code || err?.status;
      throw e;
    }
  }

  async _start() {
    this._started = true;
    this.shadowRoot.replaceChildren(h('style', {}, CSS), this._root = h('div', { class: 'app' }));
    this.render();
    try {
      [this.state.config, this.state.me] = await Promise.all([this.api('GET', 'config'), this.api('GET', 'users/me')]);
      this.state.error = null;
    } catch (err) { this.state.error = err.message; }
    await this.refresh(true);
  }

  // ------------------------------------------------------------------ data
  async loadSearches() {
    const [searches, status, prefs] = await Promise.all([
      this.api('GET', 'searches'), this.api('GET', 'status'), this.api('GET', 'notify-prefs').catch(() => ({}))]);
    this.state.searches = searches; this.state.status = status; this.state.prefs = prefs || {};
    if (this.state.selected && !this.selected()) this.state.selected = null;
  }

  async loadResults() {
    const st = this.state;
    const ask = { tab: st.tab, selected: st.selected, sort: st.sort };
    const stale = () => st.tab !== ask.tab || st.selected !== ask.selected || st.sort !== ask.sort;
    if (ask.tab === 'favs') {
      const fresh = await this.api('GET', `favourites?sort=${ask.sort}`);
      if (stale()) return;
      st.results = fresh; st.loading = false;
      return;
    }
    const s = this.selected();
    if (!s) return;
    const fresh = await this.api('GET', `searches/${s.id}/results?sort=${ask.sort}`);
    if (stale()) return;
    // Oranje puntjes blijven staan tot je de zoekopdracht verlaat, ook al zijn ze bij de zoekdienst al "gezien".
    if (this._newFor !== s.id) { this._newFor = s.id; this._newIds = new Set(); }
    for (const r of fresh) { if (r.is_new) this._newIds.add(r.id); r.is_new = this._newIds.has(r.id); }
    st.results = fresh; st.loading = false;
    if (fresh.some((r) => r.is_new) && s.unseen) {
      await this.api('POST', `searches/${s.id}/seen`); // de markering blijft tot de volgende keer laden
      await this.loadSearches();
    }
  }

  async refresh(withResults = false) {
    if (this._refreshing || !this._hass || this.state.error) { this.render(); return; }
    this._refreshing = true;
    try {
      await this.loadSearches();
      if (withResults || this.state.tab === 'favs' || this.state.selected) await this.loadResults();
    } catch (err) { this.state.error = err.message; }
    finally { this._refreshing = false; }
    this.render();
  }

  // Melding op de telefoon voor deze zoekopdracht? Standaard: focus-zoekopdrachten aan, volgen uit.
  notifyOn(s) { const v = (this.state.prefs || {})[String(s.id)]; return v === undefined ? s.kind === 'focus' : v; }
  async toggleNotify(s) {
    try { this.state.prefs = await this.api('POST', `notify-prefs/${s.id}`, { value: !this.notifyOn(s) }); }
    catch (err) { alert(err.message); }
    this.render();
  }

  selected() { return this.state.searches.find((s) => s.id === this.state.selected) || null; }

  // Zoekopdracht verlaten: de onthouden nieuwe advertenties vergeten.
  leave() { this._newFor = null; this._newIds = new Set(); }

  show(tab, id) {
    if (id !== this.state.selected || tab !== this.state.tab) this.leave();
    // Op de telefoon: een stap in de terug-geschiedenis, zodat terug-swipen naar de lijst gaat.
    if (this._narrow && !this._pushed) {
      history.pushState({ ...(history.state || {}), mpView: true }, '');
      this._pushed = true;
    }
    Object.assign(this.state, { tab, selected: id, results: [], loading: true });
    this.render();
    this.loadResults().catch((err) => { this.state.error = err.message; }).finally(() => this.render());
  }

  // ---------------------------------------------------------------- render
  render() {
    if (!this._root) return;
    // Het sorteermenu niet weggooien terwijl het openstaat.
    if (this.shadowRoot.activeElement?.classList.contains('sort')) return;
    const st = this.state;
    const viewing = st.tab === 'favs' || !!st.selected;
    this._root.className = `app${this._narrow ? ' narrow' : ''}${viewing ? ' viewing' : ''}`;
    const list = this._scrollOf('.list-pane'), res = this._scrollOf('.result-pane');
    this._root.replaceChildren(this.toolbar(), st.error ? this.errorView() : h('div', { class: 'main' },
      h('div', { class: 'pane list-pane' }, this.listHead(), h('div', { class: 'scroll' }, this.searchList())),
      h('div', { class: 'pane result-pane' }, this.resultHead(), h('div', { class: 'scroll' }, this.resultList()))));
    this._restoreScroll('.list-pane', list); this._restoreScroll('.result-pane', res);
  }
  _scrollOf(sel) { return this._root.querySelector(`${sel} .scroll`)?.scrollTop || 0; }
  _restoreScroll(sel, top) { const el = this._root.querySelector(`${sel} .scroll`); if (el) el.scrollTop = top; }

  toolbar() {
    const menu = document.createElement('ha-menu-button');
    menu.hass = this._hass; menu.narrow = this._narrow;
    const st = this.state.status;
    const statusText = !st ? '' : st.paused_until ? `⏸ tot ${time(st.paused_until)}`
      : `${st.requests_last_hour}/${st.max_requests_per_hour} per uur${st.scheduler?.in_quiet_hours ? ' · 🌙' : ''}`;
    const who = this.state.me?.name || '';
    return h('div', { class: 'toolbar' }, menu,
      h('div', { class: 'title' }, 'Marktplaats'),
      statusText && !this._narrow ? h('span', { class: 'status', title: st?.pause_reason || '' }, statusText) : null,
      h('button', { title: `Profiel ${who}`, onclick: () => this.profileDialog() }, this._narrow ? '👤' : `👤 ${who}`));
  }

  errorView() {
    return h('div', { class: 'empty' }, h('p', {}, this.state.error),
      h('button', { class: 'btn', onclick: () => { this.state.error = null; this._start(); } }, 'Opnieuw proberen'));
  }

  focusState(s) {
    if (!s.active || s.kind !== 'focus') return null;
    if (s.unseen) return 'new';
    return this.state.status?.paused_until || (s.status && s.status !== 'ok') ? 'paused' : 'live';
  }

  listHead() {
    const st = this.state;
    const focus = st.searches.filter((s) => s.kind === 'focus');
    const follows = st.searches.filter((s) => s.kind === 'follow');
    const unseen = (l) => l.reduce((n, s) => n + s.unseen, 0);
    const favs = st.searches.reduce((n, s) => n + s.favourites, 0);
    const used = st.status?.focus || { used: focus.filter((s) => s.active).length, max: st.config?.max_focus ?? 5 };
    const states = focus.map((s) => this.focusState(s)).filter(Boolean);
    const focusDot = !states.length ? null : states.includes('new') ? 'new' : states.every((x) => x === 'paused') ? 'paused' : 'live';
    const tab = (id, label, count, dot) => h('button', {
      class: `tab${st.tab === id ? ' on' : ''}`,
      onclick: () => (id === 'favs' ? this.show('favs', null)
        : (this.leave(), Object.assign(st, { tab: id, selected: null, results: [], loading: false }), this.render())),
    }, dot ? h('span', { class: `pulse ${dot}` }) : null, label, count ? h('span', { class: 'badge' }, cap(count)) : null);
    return h('div', { class: 'head' }, h('div', { class: 'tabs' },
      tab('focus', `Focus ${used.used}/${used.max}`, unseen(focus), focusDot),
      tab('follow', `Volgen ${follows.length}`, unseen(follows)),
      tab('favs', `♥ ${cap(favs)}`, 0),
      st.tab !== 'favs' ? h('button', { class: 'btn primary tab new', onclick: () => this.searchDialog(null) }, '+ Nieuw') : null));
  }

  searchList() {
    const st = this.state;
    if (st.tab === 'favs') return h('div', { class: 'empty' }, 'Je favorieten staan rechts.');
    const list = st.searches.filter((s) => s.kind === st.tab);
    if (!list.length) return h('div', { class: 'empty' }, 'Nog geen zoekopdrachten. Tik op + Nieuw.');
    return h('ul', {}, list.map((s) => {
      const failing = s.status && s.status !== 'ok';
      const total = s.total_results == null ? '' : ` · ${s.broad ? '⚠ ' : ''}${s.total_results.toLocaleString('nl-NL')} op MP`;
      const meta = failing ? `⚠ ${STATUS_TEXT[s.status] || s.status}${s.backoff_until ? ' · wacht tot ' + time(s.backoff_until) : ''}`
        : `${describe(s)}${total}${s.last_check ? ' · ' + ago(s.last_check) : ' · wacht op eerste zoekronde'}`;
      const dot = this.focusState(s);
      return h('li', { class: `search${s.id === st.selected ? ' sel' : ''}${s.active ? '' : ' off'}`, onclick: () => this.show(s.kind, s.id) },
        h('div', { class: 'row1' }, dot ? h('span', { class: `pulse ${dot}` }) : null, h('div', { class: 'q' }, title(s)),
          s.unseen ? h('span', { class: 'badge' }, cap(s.unseen)) : null,
          h('button', { class: `ghost bell${this.notifyOn(s) ? ' on' : ''}`,
            title: this.notifyOn(s) ? 'Melding op je telefoon staat aan (tik = uit)' : 'Geen melding op je telefoon (tik = aan)',
            onclick: (e) => { e.stopPropagation(); this.toggleNotify(s); } }, this.notifyOn(s) ? '🔔' : '🔕'),
          h('button', { class: 'ghost', title: 'Wijzigen', onclick: (e) => { e.stopPropagation(); this.searchDialog(s); } }, '✎')),
        h('div', { class: `meta${failing ? ' warn' : ''}` }, meta));
    }));
  }

  sortControl() {
    return h('select', {
      class: 'sort', onchange: (e) => {
        this.state.sort = e.target.value; store('mp_sort', e.target.value); e.target.blur();
        this.show(this.state.tab, this.state.selected);
      },
    }, SORTS.map(([v, label]) => h('option', { value: v, selected: v === this.state.sort }, label)));
  }

  resultHead() {
    const st = this.state;
    // ← Terug doet hetzelfde als terug-swipen (en ruimt de stap in de geschiedenis op).
    const back = this._narrow ? h('button', { class: 'btn back', onclick: () => {
      if (this._pushed) history.back(); else this.closeView();
    } }, '← Terug') : null;
    const s = this.selected();
    if (st.tab === 'favs') {
      return h('div', { class: 'head' }, back, h('h2', {}, 'Favorieten'),
        h('div', { class: 'headrow' }, h('span', { class: 'hint' }, `${st.results.length} bewaard`), this.sortControl()));
    }
    if (!s) return h('div', { class: 'head' }, h('span', { class: 'hint' }, 'Kies een zoekopdracht.'));
    return h('div', { class: 'head' }, back, h('h2', {}, title(s)),
      h('div', { class: 'hint' }, [describe(s), `${s.visible} getoond`,
        s.total_results == null ? '' : `ca. ${s.total_results.toLocaleString('nl-NL')} bij Marktplaats`].filter(Boolean).join(' · ')),
      s.broad ? h('div', { class: 'hint warn' }, '⚠ Brede zoekopdracht (meer dan 80): kan advertenties missen. Maak hem specifieker.') : null,
      h('div', { class: 'headrow' }, this.sortControl(),
        h('button', { class: 'btn', onclick: async () => { await this.api('POST', `searches/${s.id}/check`); this.refresh(true); } }, 'Nu zoeken')));
  }

  resultList() {
    const st = this.state;
    if (st.tab !== 'favs' && !st.selected) return h('div');
    if (st.loading && !st.results.length) return h('div', { class: 'empty' }, 'Laden…');
    if (!st.results.length) return h('div', { class: 'empty' }, st.tab === 'favs' ? 'Nog geen favorieten.' : 'Nog geen resultaten.');
    return h('div', {}, st.results.map((r) => this.card(r, st.tab === 'favs')));
  }

  card(r, showSearch) {
    const link = safeUrl(r.link), image = safeUrl(r.image_url);
    const open = (child) => (link ? h('a', { href: link, target: '_blank', rel: 'noopener noreferrer' }, child) : child);
    return h('div', { class: `card${r.is_new ? ' new' : ''}` },
      open(image ? h('img', { class: 'thumb', src: image, alt: '', loading: 'lazy', referrerpolicy: 'no-referrer' }) : h('div', { class: 'noimg' }, 'geen foto')),
      h('div', { class: 'body' },
        open(h('div', { class: 'ctitle' }, r.is_new ? h('span', { class: 'dot' }) : null, r.title || '(zonder titel)')),
        h('div', { class: 'price' }, r.price_text || '',
          r.price_before != null ? h('span', { class: 'was', title: 'Eerdere prijs' }, money(r.price_before)) : null,
          r.price_before != null ? h('span', { class: 'drop', title: r.price_dropped_at ? `Verlaagd ${ago(r.price_dropped_at)}` : 'Verlaagd' },
            `↓ ${money(r.price_before - r.price)}`) : null),
        r.details ? h('div', { class: 'details' }, r.details) : null,
        h('div', { class: 'sub' }, [r.city, shortDate(r.listing_date), showSearch ? r.search_query : null].filter(Boolean).join(' · '))),
      h('div', { class: 'acts' },
        h('button', { class: r.favourite ? 'on' : '', title: 'Favoriet', onclick: async () => {
          Object.assign(r, await this.api('POST', `results/${r.id}/favourite`, { value: !r.favourite }));
          if (this.state.tab === 'favs' && !r.favourite) this.state.results = this.state.results.filter((x) => x.id !== r.id);
          this.render(); this.refresh();
        } }, r.favourite ? '♥' : '♡'),
        h('button', { title: 'Weggooien', onclick: async () => {
          await this.api('POST', `results/${r.id}/hide`);
          this.state.results = this.state.results.filter((x) => x.id !== r.id);
          this.render(); this.refresh();
        } }, '🗑')));
  }

  // --------------------------------------------------------------- dialogs
  dialog(title, ...content) {
    const overlay = h('div', { class: 'overlay', onclick: (e) => { if (e.target === overlay) overlay.remove(); } },
      h('div', { class: 'dialog' }, h('h3', {}, title), ...content.filter(Boolean)));
    this.shadowRoot.append(overlay);
    return () => overlay.remove();
  }

  profileDialog() {
    const me = this.state.me || {};
    const zip = h('input', { type: 'text', value: me.home_zip || '', placeholder: '1234AB', maxlength: 7 });
    const error = h('div', { class: 'err' });
    const close = this.dialog(`Profiel: ${me.name || ''}`,
      h('div', { class: 'field' }, h('label', {}, 'Postcode van huis (voor zoeken op afstand)'), zip),
      h('div', { class: 'hint', style: 'margin-bottom:10px' }, 'Meldingen op je telefoon gaan via de Home Assistant-app; zet ze per zoekopdracht aan of uit met het belletje.'),
      error,
      h('div', { class: 'actions' },
        h('button', { class: 'btn', onclick: () => close() }, 'Annuleren'),
        h('button', { class: 'btn primary', onclick: async () => {
          try {
            this.state.me = await this.api('PATCH', 'users/me', { home_zip: zip.value });
            close(); this.render();
          } catch (err) { error.textContent = err.message; }
        } }, 'Opslaan')));
  }

  searchDialog(existing) {
    const cfg = this.state.config || { follow: { min: 30, max: 1440, default: 30 }, focus: { min: 5, max: 60, default: 10 }, max_distance_km: 300, max_focus: 5 };
    const focus = this.state.status?.focus || { used: 0, max: cfg.max_focus };
    const quotaFull = focus.used >= focus.max && !(existing && existing.kind === 'focus' && existing.active);
    const s = existing || { query: '', link: null, exclude: [], price_min: null, price_max: null, distance_km: null,
      all_nl: true, kind: 'follow', interval_minutes: cfg.follow.default, active: true };
    const link = h('input', { type: 'text', value: s.link || '', maxlength: 2000, placeholder: 'https://www.marktplaats.nl/l/auto-s/…' });
    const query = h('input', { type: 'text', value: s.query, maxlength: 120, placeholder: 'bijv. racefiets 56cm' });
    const exclude = h('input', { type: 'text', value: s.exclude.join(', '), placeholder: 'elektrisch, kapot, "dames fiets"' });
    const pmin = h('input', { type: 'number', min: 0, value: s.price_min ?? '', placeholder: 'van €' });
    const pmax = h('input', { type: 'number', min: 0, value: s.price_max ?? '', placeholder: 'tot €' });
    const km = h('input', { type: 'number', min: 1, max: cfg.max_distance_km, value: s.distance_km ?? 25 });
    const allNl = h('input', { type: 'checkbox', checked: s.all_nl });
    const interval = h('input', { type: 'number', value: s.interval_minutes });
    const active = h('input', { type: 'checkbox', checked: s.active });
    const kinds = ['focus', 'follow'].map((kind) => h('input', { type: 'radio', name: 'kind', value: kind,
      checked: s.kind === kind, disabled: kind === 'focus' && quotaFull }));
    const error = h('div', { class: 'err' });
    const intervalHint = h('div', { class: 'hint' });
    const kindValue = () => kinds.find((r) => r.checked).value;
    const syncKind = (changed) => {
      const range = cfg[kindValue()];
      interval.min = range.min; interval.max = range.max;
      if (changed) interval.value = range.default;
      intervalHint.textContent = `${range.min}–${range.max} minuten`;
    };
    kinds.forEach((r) => r.addEventListener('change', () => syncKind(true)));
    allNl.addEventListener('change', () => { km.disabled = allNl.checked; });
    // A new link brings its own search text and price: clear the form so they are taken over.
    link.addEventListener('change', () => {
      if (link.value.trim() && link.value.trim() !== (s.link || '')) { query.value = ''; pmin.value = ''; pmax.value = ''; }
    });
    syncKind(false); km.disabled = allNl.checked;

    const save = async () => {
      error.textContent = '';
      const body = {
        link: link.value.trim(), query: query.value, exclude: exclude.value.split(',').map((t) => t.trim()).filter(Boolean),
        price_min: pmin.value === '' ? null : Number(pmin.value), price_max: pmax.value === '' ? null : Number(pmax.value),
        all_nl: allNl.checked, distance_km: allNl.checked || km.value === '' ? null : Number(km.value),
        kind: kindValue(), interval_minutes: Number(interval.value), active: active.checked,
      };
      try {
        const saved = existing ? await this.api('PATCH', `searches/${existing.id}`, body) : await this.api('POST', 'searches', body);
        close();
        await this.loadSearches();
        this.show(saved.kind, saved.id);
      } catch (err) { error.textContent = err.message; }
    };
    const remove = async () => {
      if (!confirm(`"${title(existing)}" en de resultaten verwijderen?`)) return;
      await this.api('DELETE', `searches/${existing.id}`);
      close();
      if (this.state.selected === existing.id) Object.assign(this.state, { selected: null, results: [] });
      this.refresh();
    };
    const zipHint = this.state.me?.home_zip ? `Afstand vanaf ${this.state.me.home_zip}` : 'Stel eerst je postcode in (👤 rechtsboven) om op afstand te zoeken.';
    const close = this.dialog(existing ? 'Zoekopdracht wijzigen' : 'Nieuwe zoekopdracht',
      h('div', { class: 'field' }, h('label', {}, 'Marktplaats-zoeklink (optioneel)'), link),
      h('div', { class: 'hint', style: 'margin-bottom:10px' }, 'Zoek op marktplaats.nl met alle filters (merk, model, bouwjaar, km-stand …) en plak de link uit de adresbalk. Zoekterm en prijs hieronder gaan voor; laat ze leeg om die uit de link te nemen. Afstand stel je hier in.'),
      h('div', { class: 'field' }, h('label', {}, 'Zoekterm'), query),
      h('div', { class: 'field' }, h('label', {}, 'Uitsluiten (komma gescheiden, exacte woorden)'), exclude),
      h('div', { class: 'two' }, h('div', { class: 'field' }, h('label', {}, 'Prijs van'), pmin), h('div', { class: 'field' }, h('label', {}, 'Prijs tot'), pmax)),
      h('div', { class: 'two' }, h('div', { class: 'field' }, h('label', {}, 'Afstand (km)'), km), h('label', { class: 'check' }, allNl, 'Heel Nederland')),
      h('div', { class: 'hint', style: 'margin-bottom:10px' }, zipHint),
      h('div', { class: 'field' }, h('label', {}, 'Soort'),
        h('label', { class: 'check' }, kinds[0], `Focus (${focus.used}/${focus.max}): direct een melding`),
        h('label', { class: 'check' }, kinds[1], 'Volgen: alleen een teller')),
      h('div', { class: 'two' }, h('div', { class: 'field' }, h('label', {}, 'Zoeken elke (min)'), interval), h('label', { class: 'check' }, active, 'Actief')),
      intervalHint, error,
      h('div', { class: 'actions' },
        existing ? h('button', { class: 'btn danger left', onclick: remove }, 'Verwijderen') : null,
        h('button', { class: 'btn', onclick: () => close() }, 'Annuleren'),
        h('button', { class: 'btn primary', onclick: save }, 'Opslaan')));
    query.focus();
  }
}

// Een open scherm dat de nieuwe versie inlaadt, houdt tot verversen de oude: niet dubbel registreren.
if (!customElements.get('marktplaats-panel')) customElements.define('marktplaats-panel', MarktplaatsPanel);
