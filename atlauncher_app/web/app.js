/**
 * AT Launcher — Frontend Controller
 * Connects the desktop UI, dynamic 3:4 & 16:9 cover extraction slots, and Steam / local executable management to the Python backend.
 */
(function () {
  'use strict';

  const state = {
    system: null,
    settings: null,
    games: [],
    catalog: [],
    selectedSlug: '',
    activeView: 'biblioteca', // biblioteca | mods | thunderstore | config | logs | proton | settings
    libraryMode: 'grid', // grid | details
    libraryTab: 'all', // all | favorites | local
    librarySearch: '',
    sortOrder: 'recent', // recent | az | za | playtime
    originFilters: [], // ['steam', 'local']

    // Installed Mods state
    installedMods: [],
    modsFilter: 'all',
    modsSearch: '',

    // Thunderstore state
    tsPackages: [],
    tsCategories: [],
    tsSort: 'downloads',
    tsCategory: 'all',
    tsSearch: '',
    tsPage: 1,
    tsTotalPages: 1,
    tsTotal: 0,
    tsDeprecated: false,
    tsNsfw: false,
    tsPrefetchCache: {},
    onlineSourceBySlug: {},
    nexusSuggestions: {},  // slug -> {domain, name, mods} or null, asked once per session
    onlineCountBySlug: {},
    tsInflight: {},

    // Config Editor state
    configFiles: [],
    configDir: '',
    activeConfigFile: '',
    activeConfigEntries: [],
    activeConfigRaw: '',
    configPlainMode: false,

    // Logs state
    logsSource: 'logoutput',
    logsPath: '',

    // Add Game modal state
    addMode: 'local', // 'local' | 'catalog'
    addCustomCoverPath: '',
    addDetectedInstallDir: '',
    addDetectedExePath: '',
  };

  let toastTimer = null;
  let progressPollTimer = null;
  let tsSearchDebounce = null;
  let previewDebounce = null;

  // ---- Helpers ----

  const $ = (id) => document.getElementById(id);
  const t = (str, vars) => (window.AT_I18N ? window.AT_I18N.t(str, vars) : str);

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatNumber(n) {
    const loc = (window.AT_I18N && window.AT_I18N.getLocale()) || 'es-ES';
    return Number(n || 0).toLocaleString(loc);
  }

  async function apiGet(url) {
    const resp = await fetch(url, { headers: { 'Accept': 'application/json' } });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const err = new Error((data.offline ? t(data.error) : data.error) || `Error HTTP ${resp.status}`);
      err.status = resp.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  async function apiPost(url, payload = {}) {
    const token = document.querySelector('meta[name="at-api-token"]')?.getAttribute('content') || '';
    const resp = await fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'X-AT-Token': token,
      },
      body: JSON.stringify(payload),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const err = new Error((data.offline ? t(data.error) : (data.error || data.message)) || `Error HTTP ${resp.status}`);
      err.status = resp.status;
      err.data = data;
      if (data.network) setNetwork(data.network);
      throw err;
    }
    return data;
  }

  // folder:<path> loader ids ("Mod folder" in the pickers): the path, or null for other loaders
  function loaderFolderPath(loaderId) {
    const id = String(loaderId || '');
    return id.toLowerCase().startsWith('folder:') ? id.slice('folder:'.length) : null;
  }

  function showLoaderFolderRow(show, path) {
    const row = $('settings-loader-folder-row');
    if (!row) return;
    row.hidden = !show;
    const input = $('settings-loader-folder-input');
    if (input && show && path !== null && path !== undefined && document.activeElement !== input) input.value = path;
  }

  function addGameLoaderId() {
    const v = $('add-game-loader-select')?.value || '';
    if (v !== 'folder') return v;
    return `folder:${($('add-game-loader-folder-input')?.value || '').trim() || 'Mods'}`;
  }

  function showToast(message, isError = false) {
    const toast = $('update-complete-toast');
    const textEl = $('update-toast-text');
    const iconEl = $('update-toast-icon');
    if (!toast || !textEl) return;
    textEl.textContent = message;
    if (iconEl) {
      iconEl.textContent = isError ? 'error' : 'check_box';
      iconEl.className = isError
        ? 'material-symbols-outlined text-title-md text-dark-error icon-filled'
        : 'material-symbols-outlined text-title-md text-success icon-filled';
    }
    toast.removeAttribute('hidden');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.setAttribute('hidden', ''), 4200);
  }

  function startProgressPolling() {
    if (progressPollTimer) return;
    progressPollTimer = setInterval(async () => {
      try {
        const p = await apiGet('/api/progress');
        const bar = $('update-progress-bar');
        const txt = $('update-progress-text');
        if (p.active) {
          if (txt) txt.textContent = p.message || 'Procesando...';
          if (bar) bar.removeAttribute('hidden');
        } else if (bar && !bar.hasAttribute('hidden')) {
          bar.setAttribute('hidden', '');
        }
      } catch (_) {}
    }, 350);
  }

  function stopProgressPolling() {
    if (progressPollTimer) {
      clearInterval(progressPollTimer);
      progressPollTimer = null;
    }
    const bar = $('update-progress-bar');
    if (bar) bar.setAttribute('hidden', '');
  }

  async function withProgress(initialMsg, fn) {
    const bar = $('update-progress-bar');
    const txt = $('update-progress-text');
    if (txt) txt.textContent = initialMsg;
    if (bar) bar.removeAttribute('hidden');
    startProgressPolling();
    try {
      return await fn();
    } finally {
      stopProgressPolling();
    }
  }

  async function pickNativePath(options) {
    const res = await apiPost('/api/dialog/pick', options);
    return (res.path || '').trim();
  }

  function getSelectedGame() {
    return state.games.find((g) => g.slug === state.selectedSlug) || state.games[0] || null;
  }

  // ---- State Sync ----

  function ingestState(fullState, keepSelection = true) {
    state.system = fullState.system;
    state.settings = fullState.settings;
    state.games = fullState.games || [];
    state.catalog = fullState.catalog || [];
    state.nexus = fullState.nexus || null;
    state.network = fullState.network || state.network || null;

    if (!keepSelection || !state.selectedSlug || !state.games.some((g) => g.slug === state.selectedSlug)) {
      state.selectedSlug = fullState.settings.selected_game || (state.games[0] && state.games[0].slug) || '';
    }
    if (fullState.settings.library_view_mode) {
      state.libraryMode = fullState.settings.library_view_mode === 'details' ? 'details' : 'grid';
    }
    if (window.AT_I18N) {
      window.AT_I18N.applyLanguage((fullState.settings && fullState.settings.language) || 'en');
    }

    renderShellAndRail();
    renderBiblioteca();
    if (state.activeView === 'proton') renderProtonView();
    if (state.activeView === 'settings') renderSettingsView();
    renderNetworkBanner();
    scheduleNetworkRetry();
  }

  // ---- Navigation & Rail ----

  function setActiveView(view) {
    state.activeView = view;
    const viewsMap = {
      biblioteca: 'biblioteca-view',
      mods: 'mods-installed-view',
      thunderstore: 'thunderstore-view',
      config: 'config-editor-view',
      logs: 'logs-view',
      proton: 'proton-view',
      settings: 'settings-view',
    };
    Object.entries(viewsMap).forEach(([k, domId]) => {
      const el = $(domId);
      if (!el) return;
      if (k === view) el.removeAttribute('hidden');
      else el.setAttribute('hidden', '');
    });

    const navMap = {
      biblioteca: 'nav-biblioteca',
      mods: 'nav-mods-instalados',
      thunderstore: 'nav-thunderstore',
      config: 'nav-config',
      logs: 'nav-logs',
      proton: 'nav-proton',
      settings: 'nav-settings',
    };
    Object.entries(navMap).forEach(([k, navId]) => {
      const btn = $(navId);
      if (!btn) return;
      const active = k === view;
      btn.classList.toggle('bg-dark-surface-container-high', active);
      btn.classList.toggle('text-dark-on-surface', active);
      btn.classList.toggle('text-dark-on-surface-variant', !active);
    });

    if (view === 'mods') loadInstalledMods();
    if (view === 'thunderstore') loadThunderstorePackages(false);
    if (view === 'config') loadConfigFiles();
    if (view === 'logs') loadLogs();
    if (view === 'proton') renderProtonView();
    if (view === 'settings') renderSettingsView();
  }

  function selectGame(slug, options = {}) {
    const game = state.games.find((g) => g.slug === slug);
    if (!game) return;
    const changedGame = state.selectedSlug !== game.slug;
    state.selectedSlug = game.slug;

    if (changedGame) {
      state.tsPage = 1;
      state.tsCategory = 'all';
      state.tsSearch = '';
      const tsInput = $('thunderstore-search-input');
      if (tsInput) tsInput.value = '';
      const catLabel = $('thunderstore-cat-label');
      if (catLabel) catLabel.textContent = t('Todas las categorías');
    }

    // Expand selected game menu in left rail
    const menu = $('selected-game-menu');
    const toggle = $('selected-game-toggle');
    const chevron = $('selected-game-chevron');
    if (menu && menu.hasAttribute('hidden')) {
      menu.removeAttribute('hidden');
      if (toggle) toggle.setAttribute('aria-expanded', 'true');
      if (chevron) chevron.classList.add('rotate-180');
    }

    apiPost('/api/settings/update', { last_game: game.slug }).catch(() => {});
    renderShellAndRail();

    if (options.openDetails) {
      setLibraryViewMode('details');
      setActiveView('biblioteca');
      autoSearchThunderstoreForGame(game.slug);
    } else if (options.openMods) {
      setActiveView('mods');
      autoSearchThunderstoreForGame(game.slug);
    } else {
      renderBiblioteca();
      if (state.activeView === 'mods') loadInstalledMods();
      if (state.activeView === 'thunderstore') {
        state.tsPage = 1;
        loadThunderstorePackages(false);
      } else {
        autoSearchThunderstoreForGame(game.slug);
      }
      if (state.activeView === 'config') loadConfigFiles();
      if (state.activeView === 'logs') loadLogs();
      if (state.activeView === 'proton') renderProtonView();
      if (state.activeView === 'settings') renderSettingsView();
    }
  }

  function renderShellAndRail() {
    const sys = state.system;
    if (sys) {
      const pill = $('system-banner-pill');
      if (pill) pill.textContent = sys.banner_pill;
      const vLabel = $('rail-version-label');
      if (vLabel) vLabel.textContent = `v${sys.version}`;
      const infoVer = $('info-version-text');
      if (infoVer) infoVer.textContent = t('Versión {v} • Beta', { v: `v${sys.version}` });
      const infoEnv = $('info-env-text');
      if (infoEnv) infoEnv.textContent = `${sys.os_name} (${sys.desktop_session.split('•').pop().trim()})`;
      const infoOrig = $('info-origin-text');
      if (infoOrig) infoOrig.textContent = `${sys.steam_label} + ${t('Locales / Externos')}`;
    }

    const libCount = $('nav-library-count');
    if (libCount) libCount.textContent = String(state.games.length);

    const game = getSelectedGame();
    const label = $('selected-game-label');
    const modsBadge = $('selected-game-mods-count');
    const tsCount = $('selected-game-ts-count');
    const profPill = $('rail-active-profile-pill');

    if (game) {
      if (label) label.textContent = game.name;
      if (modsBadge) modsBadge.textContent = String(game.mods_count || 0);
      if (tsCount) {
        if (networkOffline()) {  // Offline the app can't tell whether a game has online mods
          tsCount.textContent = t('Sin conexión');
        } else if (game._tsSearching && game.ts_mods_count == null) {
          tsCount.textContent = '...';
        } else {
          tsCount.textContent = game.has_thunderstore
            ? (game.ts_mods_count != null ? String(game.ts_mods_count) : 'Online')
            : (usesOnlyOtherSources(game) ? (state.onlineCountBySlug[game.slug] != null ? String(state.onlineCountBySlug[game.slug]) : 'Online') : 'Local');
        }
      }
      const detailTsPill = $('detail-ts-count-pill');
      if (detailTsPill) {
        if (game.has_thunderstore && game.ts_mods_count != null) {
          detailTsPill.textContent = formatNumber(game.ts_mods_count);
          detailTsPill.removeAttribute('hidden');
        } else {
          detailTsPill.setAttribute('hidden', '');
        }
      }
      if (profPill) profPill.textContent = game.active_profile || 'Default';

      const sub = t('{game} • Perfil: {profile}{extra}', {
        game: game.name,
        profile: game.active_profile,
        extra: game.is_local_only ? t(' • Ejecutable Local') : '',
      });
      ['mods-view-game-subtitle', 'thunderstore-view-game-subtitle', 'config-view-game-subtitle', 'logs-view-game-subtitle', 'proton-view-game-subtitle', 'settings-view-game-subtitle'].forEach((id) => {
        const el = $(id);
        if (el) el.textContent = sub;
      });
    } else {
      if (label) label.textContent = t('Sin juegos');
      if (modsBadge) modsBadge.textContent = '0';
      if (tsCount) tsCount.textContent = '—';
    }
  }

  // ---- Biblioteca (Cuadrícula & Detalles + Cover Art Slots) ----

  function getFilteredSortedGames() {
    const q = state.librarySearch.trim().toLowerCase();
    let list = state.games.filter((g) => {
      if (state.libraryTab === 'favorites' && !g.is_favorite) return false;
      if (state.libraryTab === 'local' && g.origin !== 'local') return false;
      if (state.libraryTab === 'nomods' && (g.mods_count || 0) > 0) return false;  // Played vanilla, or not modded yet
      if (state.originFilters.length > 0 && !state.originFilters.includes(g.origin)) return false;
      if (q) {
        const hay = `${g.name} ${g.slug} ${g.steam_appid} ${g.origin_label}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    list = list.slice().sort((a, b) => {
      if (state.sortOrder === 'az') return a.name.localeCompare(b.name);
      if (state.sortOrder === 'za') return b.name.localeCompare(a.name);
      if (state.sortOrder === 'playtime') return (b.playtime_minutes || 0) - (a.playtime_minutes || 0);
      // 'recent': last_played_ts desc, then favorites, then mods_count, then name
      if ((b.last_played_ts || 0) !== (a.last_played_ts || 0)) {
        return (b.last_played_ts || 0) - (a.last_played_ts || 0);
      }
      if (a.is_favorite !== b.is_favorite) return a.is_favorite ? -1 : 1;
      return a.name.localeCompare(b.name);
    });
    return list;
  }

  function setLibraryViewMode(mode) {
    state.libraryMode = mode === 'details' ? 'details' : 'grid';
    const icon = $('view-mode-icon');
    if (icon) icon.textContent = state.libraryMode === 'details' ? 'list_alt' : 'grid_view';

    document.querySelectorAll('.view-mode-opt').forEach((btn) => {
      const active = btn.getAttribute('data-view-mode') === state.libraryMode;
      btn.classList.toggle('bg-dark-surface-container-high', active);
      btn.classList.toggle('text-dark-on-surface', active);
      btn.classList.toggle('text-dark-on-surface-variant', !active);
      const chk = btn.querySelector('.view-mode-check');
      if (chk) {
        if (active) chk.removeAttribute('hidden');
        else chk.setAttribute('hidden', '');
      }
    });

    apiPost('/api/settings/update', { library_view_mode: state.libraryMode }).catch(() => {});
    renderBiblioteca();
  }

  function renderBiblioteca() {
    const filtered = getFilteredSortedGames();
    const gridSec = $('library-grid-section');
    const detSec = $('library-details-section');
    const emptyState = $('empty-search-state');
    const icon = $('view-mode-icon');
    if (icon) icon.textContent = state.libraryMode === 'details' ? 'list_alt' : 'grid_view';

    if (filtered.length === 0) {
      if (gridSec) gridSec.setAttribute('hidden', '');
      if (detSec) detSec.setAttribute('hidden', '');
      if (emptyState) emptyState.removeAttribute('hidden');
      return;
    }

    if (emptyState) emptyState.setAttribute('hidden', '');

    if (state.libraryMode === 'details') {
      if (gridSec) gridSec.setAttribute('hidden', '');
      if (detSec) detSec.removeAttribute('hidden');
      renderDetailsSplitView(filtered);
    } else {
      if (detSec) detSec.setAttribute('hidden', '');
      if (gridSec) gridSec.removeAttribute('hidden');
      renderCoverGrid(filtered);
    }
  }

  function renderCoverGrid(games) {
    const grid = $('game-grid');
    if (!grid) return;

    grid.innerHTML = games.map((g) => {
      const isSelected = g.slug === state.selectedSlug;
      const statusBadge = g.is_installed
        ? `<span class="inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-success-container/95 backdrop-blur-sm text-on-success-container shadow-sm">
             <span class="material-symbols-outlined text-label-sm" aria-hidden="true">check_circle</span>
             <span class="font-label text-label-sm">${g.is_local_only ? 'Local' : escapeHtml(t('Instalado'))}</span>
           </span>`
        : `<span class="inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-dark-surface-container/90 backdrop-blur-sm text-dark-on-surface-variant border border-dark-outline-variant">
             <span class="font-label text-label-sm">${escapeHtml(t('Catálogo'))}</span>
           </span>`;

      const favClasses = g.is_favorite
        ? 'text-warning opacity-100'
        : 'text-dark-on-surface-variant opacity-0 group-hover:opacity-100 hover:text-warning';

      return `
        <article data-slug="${escapeHtml(g.slug)}" tabindex="0"
          class="game-card group flex flex-col gap-gutter-sm rounded-md cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-dark-primary">
          <div class="relative aspect-[3/4] w-full overflow-hidden rounded-md bg-dark-surface-container border ${isSelected ? 'border-accent ring-1 ring-accent/50' : 'border-dark-outline-variant/60 group-hover:border-dark-outline'} transition-all duration-state-change">
            <img src="${escapeHtml(g.cover_url)}" alt="Portada de ${escapeHtml(g.name)}" loading="lazy"
              class="w-full h-full object-cover transition-transform duration-state-change ease-state-change group-hover:scale-[1.03]">
            <div class="absolute inset-x-0 bottom-0 h-24 bg-gradient-to-t from-dark-surface-container-lowest/90 via-dark-surface-container-lowest/30 to-transparent opacity-0 group-hover:opacity-100 transition-opacity duration-state-change"></div>

            <!-- Top-Left Status Badge -->
            <div class="absolute top-gutter-sm left-gutter-sm flex items-center gap-gutter-xs">
              ${statusBadge}
            </div>

            <!-- Top-Right Favorite Toggle -->
            <button type="button" data-fav-slug="${escapeHtml(g.slug)}" aria-label="Alternar favorito"
              class="card-fav-btn absolute top-gutter-sm right-gutter-sm w-7 h-7 rounded-full bg-dark-surface-container/85 backdrop-blur-sm flex items-center justify-center transition-all duration-state-change ${favClasses}">
              <span class="material-symbols-outlined text-body-lg ${g.is_favorite ? 'icon-filled' : ''}" aria-hidden="true">star</span>
            </button>

            <!-- Hover Quick Actions -->
            <div class="absolute inset-x-gutter-sm bottom-gutter-sm flex items-center gap-gutter-xs opacity-0 group-hover:opacity-100 transition-opacity duration-state-change">
              <button type="button" data-play-slug="${escapeHtml(g.slug)}"
                class="card-play-btn flex-1 inline-flex items-center justify-center gap-1 py-1.5 px-2 rounded bg-dark-primary-container text-dark-on-primary-container font-label text-label-sm hover:opacity-95 shadow-md">
                <span class="material-symbols-outlined text-body-md icon-filled">play_arrow</span>
                <span>${escapeHtml(g.mods_count > 0 ? t('Con Mods') : t('Jugar'))}</span>
              </button>
              <button type="button" data-mods-slug="${escapeHtml(g.slug)}" title="Gestionar Mods"
                class="card-mods-btn inline-flex items-center justify-center w-8 h-7 rounded bg-dark-surface-container-high/95 border border-dark-outline-variant text-dark-on-surface hover:bg-dark-surface-container-highest shadow-md">
                <span class="material-symbols-outlined text-body-md text-accent">deployed_code</span>
              </button>
            </div>
          </div>

          <div class="flex flex-col gap-gutter-xs">
            <h3 class="font-title text-title-md text-dark-on-surface group-hover:text-dark-primary transition-colors duration-state-change truncate">${escapeHtml(g.name)}</h3>
            <p class="font-mono text-mono-sm text-dark-on-surface-variant tabular-nums truncate">${escapeHtml(g.card_subtitle)}</p>
          </div>
        </article>`;
    }).join('');

    grid.querySelectorAll('.game-card').forEach((card) => {
      const slug = card.getAttribute('data-slug');
      card.addEventListener('click', (e) => {
        if (e.target.closest('.card-fav-btn') || e.target.closest('.card-play-btn') || e.target.closest('.card-mods-btn')) return;
        selectGame(slug, { openDetails: true });
      });
      card.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') selectGame(slug, { openDetails: true });
      });
    });

    grid.querySelectorAll('.card-fav-btn').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        const slug = btn.getAttribute('data-fav-slug');
        await toggleFavorite(slug);
      });
    });

    grid.querySelectorAll('.card-play-btn').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        const slug = btn.getAttribute('data-play-slug');
        const g = state.games.find((x) => x.slug === slug);
        selectGame(slug);
        await launchSelectedGame(g && g.mods_count > 0 && (g.preloader_ready || g.runtime_auto_install));
      });
    });

    grid.querySelectorAll('.card-mods-btn').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const slug = btn.getAttribute('data-mods-slug');
        selectGame(slug, { openMods: true });
      });
    });
  }

  function renderDetailsSplitView(games) {
    const listEl = $('details-game-list');
    if (!listEl) return;

    let activeGame = games.find((g) => g.slug === state.selectedSlug);
    if (!activeGame) {
      activeGame = games[0];
      state.selectedSlug = activeGame.slug;
      renderShellAndRail();
    }

    listEl.innerHTML = games.map((g) => {
      const active = g.slug === activeGame.slug;
      return `
        <button type="button" data-detail-slug="${escapeHtml(g.slug)}"
          class="detail-list-item flex items-center justify-between gap-gutter-sm w-full px-gutter-sm py-gutter-sm rounded-md ${
            active
              ? 'bg-dark-surface-container-high border border-accent text-dark-on-surface'
              : 'border border-transparent hover:bg-dark-surface-container text-dark-on-surface-variant hover:text-dark-on-surface'
          } text-left transition-colors duration-state-change">
          <span class="flex items-center gap-gutter-sm min-w-0">
            <span class="w-7 h-7 rounded-sm bg-dark-surface-container border border-dark-outline-variant overflow-hidden shrink-0 flex items-center justify-center">
              <img src="${escapeHtml(g.icon_url)}" alt="" class="w-full h-full object-cover" loading="lazy">
            </span>
            <span class="font-label text-label-lg truncate">${escapeHtml(g.name)}</span>
          </span>
          <span class="w-2 h-2 rounded-full ${g.is_installed ? 'bg-success' : 'bg-dark-outline'} shrink-0" title="${g.is_installed ? 'Instalado' : 'No instalado'}"></span>
        </button>`;
    }).join('');

    listEl.querySelectorAll('.detail-list-item').forEach((btn) => {
      btn.addEventListener('click', () => {
        selectGame(btn.getAttribute('data-detail-slug'));
      });
    });

    // Populate Right Hero & Specs Pane
    const heroImg = $('detail-hero-img');
    if (heroImg) {
      heroImg.src = activeGame.hero_url;
      heroImg.alt = `Banner de ${activeGame.name}`;
    }
    const heroTitle = $('detail-hero-title');
    if (heroTitle) heroTitle.textContent = activeGame.name;
    const heroMods = $('detail-hero-mods');
    if (heroMods) heroMods.textContent = `${activeGame.mods_count} mod${activeGame.mods_count === 1 ? '' : 's'}`;
    const heroOrigin = $('detail-hero-origin-badge');
    if (heroOrigin) heroOrigin.textContent = t(activeGame.origin_label);

    const favIcon = $('detail-fav-icon');
    const favBtn = $('detail-fav-btn');
    if (favIcon && favBtn) {
      favIcon.classList.toggle('icon-filled', activeGame.is_favorite);
      favBtn.classList.toggle('text-warning', activeGame.is_favorite);
    }

    $('detail-disk-size').textContent = activeGame.disk_size_label;
    $('detail-updated-date').textContent = activeGame.updated_label;
    $('detail-loader-version').textContent = activeGame.bepinex_version;
    $('detail-playtime').textContent = activeGame.playtime_label;
    $('detail-mods-summary').textContent = t('{n} mods ({active} activos) • Perfil: {profile}', {
      n: activeGame.mods_count,
      active: activeGame.active_mods_count,
      profile: activeGame.active_profile,
    });
    const relSession = t(activeGame.last_played_label);
    $('detail-status').textContent = activeGame.is_installed
      ? `${t('Instalado')}${activeGame.is_local_only ? ' (Local)' : ''} • ${relSession}`
      : t('No configurada');
    $('detail-platform').textContent = activeGame.platform_label;
    $('detail-steam-id').textContent = activeGame.steam_id_label;
    $('detail-origin').textContent = t(activeGame.origin_label);
    $('detail-loader').textContent = activeGame.mod_loader_label;
    $('detail-last-session').textContent = relSession;
  }

  async function toggleFavorite(slug) {
    try {
      const res = await apiPost('/api/games/favorite', { slug });
      const g = state.games.find((x) => x.slug === slug);
      if (g) g.is_favorite = res.favorite;
      renderBiblioteca();
      showToast(res.favorite ? t('Añadido a Favoritos') : t('Eliminado de Favoritos'));
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function launchSelectedGame(modded) {
    const game = getSelectedGame();
    if (!game) return;
    try {
      const res = await withProgress(`Preparando lanzamiento de ${game.name}...`, () =>
        apiPost('/api/launch', { game: game.slug, modded })
      );
      if (res.state) ingestState(res.state, true);
      showToast(res.message);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  // ---- Installed Mods View ----

  async function loadInstalledMods() {
    const game = getSelectedGame();
    if (!game) return;
    try {
      const data = await apiGet(`/api/mods?game=${encodeURIComponent(game.slug)}`);
      state.installedMods = data.mods || [];
      game.mods_count = data.total;
      game.active_mods_count = data.active;
      renderShellAndRail();
      renderInstalledMods(data);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function renderInstalledMods(meta) {
    const banner = $('mods-update-banner');
    const bannerText = $('mods-update-banner-text');
    const updatesCount = state.installedMods.filter((m) => m.has_update).length;
    if (banner) {
      if (updatesCount > 0) {
        banner.removeAttribute('hidden');
        if (bannerText) {
          bannerText.textContent = updatesCount === 1
            ? 'Hay 1 actualización disponible en Thunderstore'
            : `Hay ${updatesCount} actualizaciones disponibles en Thunderstore`;
        }
      } else {
        banner.setAttribute('hidden', '');
      }
    }

    const total = state.installedMods.length;
    const activeCount = state.installedMods.filter((m) => m.enabled).length;
    const summary = $('mods-count-summary');
    if (summary) {
      summary.textContent = t('{total} mods instalados ({active} activos, {inactive} desactivados)', {
        total,
        active: activeCount,
        inactive: total - activeCount,
      });
    }

    const q = state.modsSearch.trim().toLowerCase();
    const filtered = state.installedMods.filter((m) => {
      if (state.modsFilter === 'active' && !m.enabled) return false;
      if (state.modsFilter === 'inactive' && m.enabled) return false;
      if (state.modsFilter === 'updates' && !m.has_update) return false;
      if (q && !`${m.name} ${m.author} ${m.description}`.toLowerCase().includes(q)) return false;
      return true;
    });

    const listEl = $('installed-mods-list');
    if (!listEl) return;

    if (filtered.length === 0) {
      listEl.innerHTML = `
        <div class="p-gutter-xl flex flex-col items-center justify-center text-center gap-gutter-sm">
          <span class="material-symbols-outlined text-display-lg text-dark-on-surface-variant opacity-50">deployed_code</span>
          <p class="font-title text-title-md text-dark-on-surface">${escapeHtml(total === 0 ? t('Aún no hay mods instalados en este perfil') : t('Ningún mod coincide con el filtro actual'))}</p>
          <p class="font-body text-body-md text-dark-on-surface-variant">Thunderstore • .zip / .7z / .rar / .dll</p>
        </div>`;
      return;
    }

    listEl.innerHTML = filtered.map((m) => {
      const iconHtml = m.icon_url
        ? `<img src="/api/mod-icon?url=${encodeURIComponent(m.icon_url)}" alt="" class="w-full h-full object-cover" onerror="this.parentElement.innerHTML='<span class=\\'material-symbols-outlined text-title-md\\'>extension</span>'">`
        : `<span class="material-symbols-outlined text-title-md">${m.is_bepinex_pack ? 'deployed_code' : 'extension'}</span>`;

      const badges = [];
      if (m.is_bepinex_pack && !m.other_loader) {  // An old loader's runtime is only "won't load" (below)
        badges.push(`<span class="inline-flex items-center px-gutter-sm py-gutter-xs rounded-full bg-dark-surface-container-highest text-dark-on-surface font-label text-label-sm">${escapeHtml(runtimeBadgeLabel(getSelectedGame()))}</span>`);
      }
      const modSource = m.effective_source || m.source || '';
      // (MelonLoader comes from its own "source": its runtime badge already says so)
      const sameAsRuntime = m.is_bepinex_pack && sourceLabel(modSource) === runtimeBadgeLabel(getSelectedGame());
      if (modSource && modSource !== 'thunderstore' && modSource !== 'local' && !sameAsRuntime) {
        badges.push(`<span class="inline-flex items-center px-gutter-sm py-gutter-xs rounded-full bg-dark-surface-container-highest text-dark-on-surface font-label text-label-sm">${escapeHtml(sourceLabel(modSource))}</span>`);
      }
      if (m.is_local) {
        badges.push(`<span class="inline-flex items-center px-gutter-sm py-gutter-xs rounded-full bg-dark-secondary-container text-dark-on-secondary-container font-label text-label-sm">Local</span>`);
      }
      if (m.has_update) {
        badges.push(`<span class="inline-flex items-center px-gutter-sm py-gutter-xs rounded-full bg-dark-surface-container-highest text-warning font-label text-label-sm">Nueva v${escapeHtml(m.latest_version)}</span>`);
      }
      if (m.other_loader) {
        // Installed when the game used another loader (e.g. BepInEx before it moved to MelonLoader): it won't load
        const current = (getSelectedGame() || {}).mod_loader_label || '';
        const why = t('Se instaló para {loader}, pero este juego usa {current}: no se cargará. Desinstálalo y vuelve a instalarlo.', { loader: m.other_loader, current });
        badges.push(`<span class="inline-flex items-center px-gutter-sm py-gutter-xs rounded-full bg-dark-surface-container-highest text-warning font-label text-label-sm" title="${escapeHtml(why)}">${escapeHtml(t('Para {loader}: no se carga', { loader: m.other_loader }))}</span>`);
      }

      const depsLine = m.dependencies && m.dependencies.length > 0
        ? `<p class="font-mono text-mono-sm text-dark-on-surface-variant opacity-80 truncate">Dependencias (${m.dependencies.length}): ${escapeHtml(m.dependencies.join(', '))}</p>`
        : '';

      return `
        <div class="flex items-center justify-between gap-gutter-md px-gutter-md py-gutter-md">
          <div class="flex items-start gap-gutter-md min-w-0">
            <div class="w-11 h-11 rounded bg-dark-surface-container-high border border-dark-outline-variant overflow-hidden flex items-center justify-center ${m.is_bepinex_pack ? 'text-accent' : 'text-dark-on-surface-variant'} shrink-0">
              ${iconHtml}
            </div>
            <div class="flex flex-col gap-gutter-xs min-w-0">
              <div class="flex flex-wrap items-center gap-gutter-sm">
                <span class="font-title text-title-md text-dark-on-surface">${escapeHtml(m.name)}</span>
                <span class="font-mono text-mono-sm text-dark-on-surface-variant tabular-nums">v${escapeHtml(m.version)}</span>
                ${m.author ? `<span class="font-body text-body-md text-dark-on-surface-variant">${escapeHtml(t('por {author}', { author: m.author }))}</span>` : ''}
                ${badges.join('')}
              </div>
              <p class="font-body text-body-md text-dark-on-surface-variant truncate">${escapeHtml(m.description || t('Sin descripción'))}</p>
              ${depsLine}
            </div>
          </div>

          <div class="flex items-center gap-gutter-sm shrink-0">
            ${m.has_update ? `
              <button type="button" data-update-mod="${escapeHtml(m.full_name)}" data-update-url="${escapeHtml(m.update_url || '')}"
                class="mod-row-update-btn inline-flex items-center justify-center px-gutter-md py-gutter-xs rounded bg-dark-surface-container-high text-dark-on-surface border border-dark-outline-variant hover:bg-dark-surface-container-highest">
                <span class="font-label text-label-lg">${escapeHtml(m.update_url ? t('Abrir en Nexus') : t('Actualizar'))}</span>
              </button>` : ''}
            ${m.website_url ? `
              <button type="button" data-open-url="${escapeHtml(m.website_url)}" aria-label="Abrir página del mod" title="Abrir sitio web"
                class="mod-row-url-btn inline-flex items-center justify-center w-8 h-8 rounded text-dark-on-surface-variant hover:bg-dark-surface-container-high hover:text-dark-on-surface">
                <span class="material-symbols-outlined text-body-lg">public</span>
              </button>` : ''}
            <button type="button" data-delete-mod="${escapeHtml(m.full_name)}" aria-label="Desinstalar mod" title="Desinstalar"
              class="mod-row-del-btn inline-flex items-center justify-center w-8 h-8 rounded text-dark-on-surface-variant hover:bg-dark-surface-container-high hover:text-dark-error">
              <span class="material-symbols-outlined text-body-lg">delete</span>
            </button>
            <button type="button" role="switch" aria-checked="${m.enabled ? 'true' : 'false'}" data-toggle-mod="${escapeHtml(m.full_name)}" data-enabled="${m.enabled ? '1' : '0'}"
              class="mod-row-toggle relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent ${m.enabled ? 'bg-accent' : 'bg-dark-surface-container-highest'} transition-colors duration-state-change">
              <span class="pointer-events-none inline-block h-5 w-5 ${m.enabled ? 'translate-x-5' : 'translate-x-0'} rounded-full bg-light-on-primary transition-transform duration-state-change"></span>
            </button>
          </div>
        </div>`;
    }).join('');

    listEl.querySelectorAll('.mod-row-toggle').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const game = getSelectedGame();
        if (!game) return;
        const fullName = btn.getAttribute('data-toggle-mod');
        const current = btn.getAttribute('data-enabled') === '1';
        try {
          await apiPost('/api/mods/toggle', { game: game.slug, full_name: fullName, enabled: !current });
          await loadInstalledMods();
          const st = await apiGet('/api/state');
          ingestState(st, true);
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });

    listEl.querySelectorAll('.mod-row-del-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const game = getSelectedGame();
        if (!game) return;
        const fullName = btn.getAttribute('data-delete-mod');
        try {
          await apiPost('/api/mods/uninstall', { game: game.slug, full_name: fullName });
          showToast(`Mod desinstalado: ${fullName}`);
          await loadInstalledMods();
          const st = await apiGet('/api/state');
          ingestState(st, true);
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });

    listEl.querySelectorAll('.mod-row-url-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        apiPost('/api/open-path', { target: btn.getAttribute('data-open-url') }).catch(() => {});
      });
    });

    listEl.querySelectorAll('.mod-row-update-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const game = getSelectedGame();
        if (!game) return;
        const fullName = btn.getAttribute('data-update-mod');
        const updateUrl = btn.getAttribute('data-update-url');
        if (updateUrl) {
          apiPost('/api/open-path', { target: updateUrl }).catch(() => {});
          showToast(t('Pulsa "Mod Manager Download" en Nexus Mods; AT Launcher instalará el mod.'));
          return;
        }
        try {
          const res = await withProgress(`Actualizando ${fullName}...`, () =>
            apiPost('/api/mods/update', { game: game.slug, full_names: [fullName] })
          );
          if (!showUpdateProblems(res)) showToast(`${res.updated_count} mod actualizado correctamente`);
          await loadInstalledMods();
          const st = await apiGet('/api/state');
          ingestState(st, true);
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });
  }

  /** Toast for mods an update couldn't do (errors, or Nexus files a free account gets from the website). */
  function showUpdateProblems(res) {
    const errors = (res && res.errors) || [];
    const viaSite = (res && res.via_site) || [];
    if (!errors.length && !viaSite.length) return false;
    const parts = [];
    if (res.updated_count) parts.push(t('{n} mods actualizados.', { n: res.updated_count }));
    if (viaSite.length) parts.push(t('Actualiza desde Nexus Mods ("Abrir en Nexus"): {mods}.', { mods: viaSite.join(', ') }));
    if (errors.length) parts.push(t('No se pudieron actualizar: {mods}', { mods: errors.join('; ') }));
    showToast(parts.join(' '), errors.length > 0);
    return true;
  }

  // ---- Thunderstore Online Catalog View ----

  // ---- Online mod sources (Thunderstore, Hollow Knight Mods, ...) ----
  const SOURCE_LABELS = { thunderstore: 'Thunderstore', hk_modlinks: 'Hollow Knight Mods', melonloader: 'MelonLoader', nexus: 'Nexus Mods', local: 'Local' };

  function sourceLabel(id) {
    return SOURCE_LABELS[id] || id;
  }

  function gameSourceIds(game) {
    return ((game && game.online_sources) || []).map((s) => s.id);
  }

  // Games modded only through other sources (e.g. Hollow Knight) never use the Thunderstore screens
  function usesOnlyOtherSources(game) {
    const ids = gameSourceIds(game);
    return ids.length > 0 && !ids.includes('thunderstore');
  }

  // Badge for the mod that is the game's loader runtime (BepInExPack, Modding API...)
  function runtimeBadgeLabel(game) {
    const loader = (game && game.mod_loader) || 'bepinex';
    return loader.startsWith('bepinex') ? 'BepInEx' : ((game && game.mod_loader_runtime_label) || loader);
  }

  function localImportToast(game, res) {
    const runtime = game.mod_loader_runtime_label || game.mod_loader_label || '';
    if (res.runtime_installed && res.runtime_installed.length) {
      showToast(t('Instalado {name} (y {deps})', { name: res.mod.name, deps: runtime }));
    } else {
      showToast(`Mod local instalado: ${res.mod.name}`);
    }
    if (res.runtime_error) {
      showToast(t('{name} se instalará al iniciar con mods ({error})', { name: runtime, error: res.runtime_error }), true);
    }
  }

  function currentOnlineSource(game) {
    const ids = gameSourceIds(game);
    const picked = game ? state.onlineSourceBySlug[game.slug] : '';
    if (picked && ids.includes(picked)) return picked;
    return ids[0] || 'thunderstore';
  }

  function renderOnlineSourceSwitcher(game) {
    const wrap = $('online-source-switcher');
    if (!wrap) return;
    const sources = (game && game.online_sources) || [];
    if (sources.length < 2) {
      wrap.setAttribute('hidden', '');
      wrap.innerHTML = '';
      return;
    }
    const cur = currentOnlineSource(game);
    wrap.removeAttribute('hidden');
    wrap.innerHTML = sources.map((s) => `
      <button type="button" role="tab" aria-selected="${s.id === cur}" data-source="${escapeHtml(s.id)}"
        class="online-source-btn inline-flex items-center px-gutter-md py-gutter-xs rounded-full border font-label text-label-lg transition-colors duration-state-change ${s.id === cur ? 'bg-dark-primary-container text-dark-on-primary-container border-transparent' : 'bg-dark-surface-container-high text-dark-on-surface-variant border-dark-outline-variant hover:text-dark-on-surface'}">
        ${escapeHtml(s.name)}
      </button>`).join('');
    wrap.querySelectorAll('.online-source-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const id = btn.getAttribute('data-source') || '';
        if (!id || id === currentOnlineSource(game)) return;
        state.onlineSourceBySlug[game.slug] = id;
        state.tsPage = 1;
        state.tsCategory = 'all';
        if ($('thunderstore-cat-label')) $('thunderstore-cat-label').textContent = 'Todas las categorías';
        loadThunderstorePackages(false);
      });
    });
  }

  function renderOnlineResults(data, sourceName) {
    renderThunderstoreCategories();
    const summaryEl = $('thunderstore-count-summary');
    if (summaryEl) {
      summaryEl.textContent = data.total > 0
        ? t('Mostrando {start}–{end} de {total} mods en {source}', {
            start: data.start_index,
            end: data.end_index,
            total: formatNumber(data.total),
            source: sourceName,
          })
        : t('No se encontraron resultados');
    }
    if ($('ts-page-indicator')) $('ts-page-indicator').textContent = `${state.tsPage} / ${state.tsTotalPages}`;
    if ($('ts-prev-page-btn')) $('ts-prev-page-btn').disabled = state.tsPage <= 1;
    if ($('ts-next-page-btn')) $('ts-next-page-btn').disabled = state.tsPage >= state.tsTotalPages;
    renderThunderstoreList();
  }

  function renderOnlineSourceHint(source, data) {
    const el = $('online-source-hint');
    if (!el) return;
    let text = '';
    if (source === 'nexus' && data) {
      text = data.download_via_site
        ? t('Cuenta gratuita de Nexus: usa "Abrir en Nexus" y pulsa "Mod Manager Download"; AT Launcher instalará el mod. Para buscar uno concreto, pega su enlace o su número.')
        : t('Nexus Mods muestra aquí los mods populares y recientes. Para buscar uno concreto, pega su enlace o su número.');
    }
    el.textContent = text;
    el.toggleAttribute('hidden', !text);
  }

  // "This game also has mods on Nexus Mods": offered for a game with no Nexus link whose title matches one
  async function renderNexusSuggestion(game) {
    const box = $('nexus-suggestion');
    if (!box) return;
    box.setAttribute('hidden', '');
    const linked = ((game && game.online_sources) || []).some((s) => s.id === 'nexus');
    if (!game || linked || !(state.nexus && state.nexus.connected)) return;
    let sug = state.nexusSuggestions[game.slug];
    if (sug === undefined) {
      try {
        sug = (await apiGet(`/api/nexus/suggestion?game=${encodeURIComponent(game.slug)}`)).suggestion || null;
      } catch (_) {
        sug = null;
      }
      state.nexusSuggestions[game.slug] = sug;
    }
    const current = getSelectedGame();
    if (!sug || !current || current.slug !== game.slug) return;
    const text = $('nexus-suggestion-text');
    if (text) {
      text.textContent = t('{game} también tiene {mods} mods en Nexus Mods (nexusmods.com/{domain}). ¿Vincularlo para verlos aquí?', {
        game: game.name, mods: formatNumber(sug.mods), domain: sug.domain,
      });
    }
    box.dataset.slug = game.slug;
    box.dataset.domain = sug.domain;
    box.removeAttribute('hidden');
  }

  async function answerNexusSuggestion(link) {
    const box = $('nexus-suggestion');
    const slug = (box && box.dataset.slug) || '';
    if (!slug) return;
    try {
      // Declining saves an empty domain: the user's choice, so the suggestion doesn't come back
      const res = await apiPost('/api/games/update', { slug, nexus_domain: link ? (box.dataset.domain || '') : '' });
      state.nexusSuggestions[slug] = null;
      box.setAttribute('hidden', '');
      ingestState(res.state, true);
      if (link) {
        state.onlineSourceBySlug[slug] = 'nexus';
        state.tsPage = 1;
        showToast(t('Dominio de Nexus Mods: {domain}', { domain: (getSelectedGame() || {}).nexus_domain || box.dataset.domain }));
        loadThunderstorePackages(false);
      }
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function renderNexusConnectState(game) {
    const listEl = $('thunderstore-mods-list');
    const summaryEl = $('thunderstore-count-summary');
    if (summaryEl) summaryEl.textContent = t('Nexus Mods: cuenta sin conectar');
    if (!listEl) return;
    listEl.innerHTML = `
      <div class="p-gutter-xl flex flex-col items-center justify-center text-center gap-gutter-md">
        <span class="material-symbols-outlined text-display-lg text-accent opacity-80">key</span>
        <div class="flex flex-col gap-gutter-xs max-w-lg">
          <h2 class="font-headline text-headline-md text-dark-on-surface">${escapeHtml(t('Conecta tu cuenta de Nexus Mods'))}</h2>
          <p class="font-body text-body-md text-dark-on-surface-variant">${escapeHtml(t('Para ver e instalar mods de {game} desde Nexus Mods, pega tu clave de API en Ajustes → Nexus Mods.', { game: game.name }))}</p>
        </div>
        <button id="nexus-goto-settings-btn" type="button" class="px-gutter-md py-gutter-xs rounded bg-dark-primary-container text-dark-on-primary-container font-label text-label-lg hover:opacity-90">${escapeHtml(t('Ir a Ajustes'))}</button>
      </div>`;
    $('nexus-goto-settings-btn')?.addEventListener('click', () => {
      setActiveView('settings');
      const sec = $('settings-nexus-section');
      if (sec) sec.scrollIntoView({ block: 'start' });
      $('nexus-api-key-input')?.focus();
    });
  }

  async function loadOtherSourcePackages(game, source, forceRefresh) {
    const summaryEl = $('thunderstore-count-summary');
    const name = sourceLabel(source);
    renderOnlineSourceHint(source, null);
    if (source === 'nexus' && !(state.nexus && state.nexus.connected)) {
      state.onlineExtras = null;
      state.tsPackages = [];
      renderNexusConnectState(game);
      return;
    }
    if (summaryEl) summaryEl.textContent = t('Consultando {source}...', { source: name });
    try {
      const qs = new URLSearchParams({
        game: game.slug,
        source,
        refresh: forceRefresh ? '1' : '0',
        search: state.tsSearch,
        sort: state.tsSort,
        category: state.tsCategory,
        page: String(state.tsPage),
        per_page: '20',
        deprecated: state.tsDeprecated ? '1' : '0',
        nsfw: state.tsNsfw ? '1' : '0',
      });
      const data = await withProgress(t('Cargando mods de {game} desde {source}...', { game: game.name, source: name }), () =>
        apiGet(`/api/mods/online?${qs.toString()}`)
      );
      if (state.selectedSlug !== game.slug || currentOnlineSource(game) !== source) return;
      if (isDefaultThunderstoreQuery()) state.onlineCountBySlug[game.slug] = data.total_catalog;
      state.tsPackages = data.packages || [];
      state.tsCategories = data.categories || [];
      state.tsPage = data.page || 1;
      state.tsTotalPages = data.total_pages || 1;
      state.tsTotal = data.total || 0;
      state.onlineExtras = data;
      renderShellAndRail();
      renderOnlineSourceHint(source, data);
      renderOnlineResults(data, name);
    } catch (err) {
      // 4xx: the source answered and said why (a link for another game, an expired key...); else it's the connection
      const answered = err.status >= 400 && err.status < 500;
      if (state.selectedSlug !== game.slug || currentOnlineSource(game) !== source) return;
      await showListFailure(game, name, err, answered ? err.message : t('Error al conectar con {source}', { source: name }));
    }
  }

  // ---- No internet / offline mode ----
  function networkOffline() {
    return Boolean(state.network && !state.network.online);
  }

  function setNetwork(net) {
    if (!net) return;
    const was = networkOffline();
    state.network = net;
    renderNetworkBanner();
    if (was !== networkOffline()) renderShellAndRail();
    scheduleNetworkRetry();
  }

  async function refreshNetwork() {
    try {
      setNetwork(await apiGet('/api/network'));
    } catch (_) { /* The local server itself is unreachable: nothing to show */ }
  }

  function renderSwitch(toggle, on) {
    if (!toggle) return;
    toggle.setAttribute('aria-checked', on ? 'true' : 'false');
    toggle.classList.toggle('bg-accent', on);
    toggle.classList.toggle('bg-dark-surface-container-highest', !on);
    const knob = toggle.querySelector('span');
    if (knob) {
      knob.classList.toggle('translate-x-5', on);
      knob.classList.toggle('translate-x-0', !on);
    }
  }

  function renderNetworkBanner() {
    const net = state.network || {};
    renderSwitch($('settings-offline-toggle'), Boolean(net.offline_mode));
    const banner = $('network-banner');
    if (!banner) return;
    banner.hidden = !networkOffline();
    const text = $('network-banner-text');
    if (text) {
      text.textContent = net.offline_mode
        ? t('Modo sin conexión activado: AT Launcher no se conecta a internet.')
        : t('Sin conexión a internet: puedes jugar y gestionar tus mods instalados.');
    }
    const retry = $('network-retry-btn');
    if (retry) retry.hidden = Boolean(net.offline_mode);
    const off = $('network-offline-off-btn');
    if (off) off.hidden = !net.offline_mode;
  }

  let networkRetryTimer = null;
  function scheduleNetworkRetry() {
    clearTimeout(networkRetryTimer);
    networkRetryTimer = null;
    const net = state.network || {};
    if (!networkOffline() || net.offline_mode) return;
    networkRetryTimer = setTimeout(() => checkNetwork(false), 60000);  // Comes back by itself when the internet does
  }

  async function checkNetwork(manual = true) {
    const btns = [$('network-retry-btn'), $('offline-screen-retry-btn')].filter(Boolean);
    btns.forEach((b) => { b.disabled = true; });
    try {
      const res = await apiPost('/api/network/check', {});
      setNetwork(res.network);
      if (manual) showToast(networkOffline() ? t('Sigue sin haber conexión a internet.') : t('Conexión recuperada.'), networkOffline());
      if (!networkOffline() && state.activeView === 'thunderstore') loadThunderstorePackages(true);
    } catch (err) {
      if (manual) showToast(err.message, true);
    } finally {
      btns.forEach((b) => { b.disabled = false; });
      scheduleNetworkRetry();
    }
  }

  async function setOfflineMode(on) {
    try {
      const res = await apiPost('/api/settings/update', { offline_mode: Boolean(on) });
      ingestState(res.state, true);
      showToast(on ? t('Modo sin conexión activado.') : t('Modo sin conexión desactivado.'));
      if (state.activeView === 'thunderstore') loadThunderstorePackages(!on);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function renderOfflineState(game, sourceName) {
    const listEl = $('thunderstore-mods-list');
    const summaryEl = $('thunderstore-count-summary');
    const net = state.network || {};
    const title = net.offline_mode ? t('Modo sin conexión activado') : t('No hay conexión a internet');
    state.tsPackages = [];
    if (summaryEl) summaryEl.textContent = title;
    if ($('ts-page-indicator')) $('ts-page-indicator').textContent = '1 / 1';
    if (!listEl) return;
    const btnClass = 'inline-flex items-center justify-center px-gutter-md py-gutter-xs rounded font-label text-label-lg';
    listEl.innerHTML = `
      <div class="p-gutter-xl flex flex-col items-center justify-center text-center gap-gutter-md">
        <span class="material-symbols-outlined text-display-lg text-dark-on-surface-variant opacity-80" aria-hidden="true">cloud_off</span>
        <div class="flex flex-col gap-gutter-xs max-w-lg">
          <h2 class="font-headline text-headline-md text-dark-on-surface">${escapeHtml(title)}</h2>
          <p class="font-body text-body-md text-dark-on-surface-variant">${escapeHtml(t('Para ver y descargar mods de {source} hace falta internet. Mientras tanto puedes jugar, usar tus mods instalados, cambiar de perfil y editar configuraciones.', { source: sourceName }))}</p>
        </div>
        <div class="flex flex-wrap items-center justify-center gap-gutter-sm">
          ${net.offline_mode
            ? `<button id="offline-screen-off-btn" type="button" class="${btnClass} bg-dark-primary-container text-dark-on-primary-container hover:opacity-90">${escapeHtml(t('Desactivar modo sin conexión'))}</button>`
            : `<button id="offline-screen-retry-btn" type="button" class="${btnClass} bg-dark-primary-container text-dark-on-primary-container hover:opacity-90 disabled:opacity-50">${escapeHtml(t('Reintentar'))}</button>`}
          <button id="offline-screen-installed-btn" type="button" class="${btnClass} bg-dark-surface-container-high text-dark-on-surface border border-dark-outline-variant hover:bg-dark-surface-container-highest">${escapeHtml(t('Ver mods instalados'))}</button>
        </div>
      </div>`;
    $('offline-screen-retry-btn')?.addEventListener('click', () => checkNetwork(true));
    $('offline-screen-off-btn')?.addEventListener('click', () => setOfflineMode(false));
    $('offline-screen-installed-btn')?.addEventListener('click', () => setActiveView('mods'));
  }

  function renderListError(message) {
    const listEl = $('thunderstore-mods-list');
    state.tsPackages = [];
    if (!listEl) return;
    listEl.innerHTML = `
      <div class="p-gutter-xl flex flex-col items-center justify-center text-center gap-gutter-md">
        <span class="material-symbols-outlined text-display-lg text-dark-on-surface-variant opacity-80" aria-hidden="true">error</span>
        <p class="font-body text-body-md text-dark-on-surface-variant max-w-lg">${escapeHtml(message)}</p>
      </div>`;
  }

  // A list that failed to load: the no-internet screen when that's why, else the error. Never the last game's list.
  async function showListFailure(game, sourceName, err, summaryText) {
    if (state.selectedSlug !== game.slug) return;
    if (err && err.data && err.data.network) setNetwork(err.data.network);
    else await refreshNetwork();
    if (networkOffline()) {
      renderOfflineState(game, sourceName);
      return;
    }
    const summaryEl = $('thunderstore-count-summary');
    if (summaryEl) summaryEl.textContent = summaryText;
    renderListError(err.message);
    showToast(err.message, true);
  }

  function isDefaultThunderstoreQuery() {
    return (
      !state.tsSearch &&
      state.tsCategory === 'all' &&
      state.tsPage === 1 &&
      state.tsSort === 'downloads' &&
      !state.tsDeprecated &&
      !state.tsNsfw
    );
  }

  function unlinkedHint(game) {
    if ((game.mod_loader || 'bepinex').startsWith('bepinex')) {
      return t('Puedes importar mods (.zip / .7z / .rar / .dll) desde "Mods Instalados → + Mod local", o vincular su comunidad de Thunderstore aquí mismo:');
    }
    return t('{game} usa {loader}. Descarga sus mods (por ejemplo de Nexus Mods) e impórtalos desde "Mods Instalados → + Mod local"; {runtime} se instala sola. También puedes vincular una comunidad de Thunderstore:', {
      game: game.name,
      loader: game.mod_loader_label || game.mod_loader,
      runtime: game.mod_loader_runtime_label || game.mod_loader_label || '',
    });
  }

  function renderThunderstoreUnlinkedState(game) {
    const listEl = $('thunderstore-mods-list');
    const summaryEl = $('thunderstore-count-summary');
    if (summaryEl) summaryEl.textContent = 'Sin comunidad de Thunderstore vinculada';
    if (!listEl) return;
    listEl.innerHTML = `
      <div class="p-gutter-xl flex flex-col items-center justify-center text-center gap-gutter-md">
        <span class="material-symbols-outlined text-display-lg text-accent opacity-80">cloud_off</span>
        <div class="flex flex-col gap-gutter-xs max-w-lg">
          <h2 class="font-headline text-headline-md text-dark-on-surface">${escapeHtml(game.name)} no tiene un slug de Thunderstore asignado</h2>
          <p class="font-body text-body-md text-dark-on-surface-variant">${escapeHtml(unlinkedHint(game))}</p>
        </div>
        <div class="flex items-center gap-gutter-sm">
          <input id="ts-inline-slug-input" type="text" placeholder="Slug en thunderstore.io (ej. lethal-company, valheim)" class="w-72 rounded bg-dark-surface-container border border-dark-outline-variant px-gutter-md py-gutter-xs font-mono text-mono-sm text-dark-on-surface focus:border-accent focus:ring-0">
          <button id="ts-inline-link-btn" type="button" class="px-gutter-md py-gutter-xs rounded bg-dark-primary-container text-dark-on-primary-container font-label text-label-lg hover:opacity-90">${escapeHtml(t('Vincular catálogo'))}</button>
        </div>
      </div>`;
    const linkBtn = $('ts-inline-link-btn');
    if (linkBtn) {
      linkBtn.addEventListener('click', async () => {
        const val = ($('ts-inline-slug-input')?.value || '').trim().toLowerCase();
        if (!val) return;
        try {
          delete state.tsPrefetchCache[game.slug];
          const res = await apiPost('/api/games/update', { slug: game.slug, thunderstore_slug: val });
          ingestState(res.state, true);
          loadThunderstorePackages(true);
        } catch (err) {
          showToast(err.message, true);
        }
      });
    }
  }

  function applyThunderstoreResponse(game, data, renderDom = true) {
    if (data.network && !data._networkSeen) {  // Kept answers are shown again later: their network state is old by then
      data._networkSeen = true;
      setNetwork(data.network);
    }
    game.has_thunderstore = Boolean(data.has_thunderstore);
    if (data.thunderstore_slug) {
      game.thunderstore_slug = data.thunderstore_slug;
    }
    game.ts_mods_count = data.has_thunderstore ? data.total_catalog : null;

    if (state.selectedSlug === game.slug) {
      state.tsPackages = data.packages || [];
      state.tsCategories = data.categories || [];
      state.tsPage = data.page || 1;
      state.tsTotalPages = data.total_pages || 1;
      state.tsTotal = data.total || 0;
    }

    renderShellAndRail();
    if (!renderDom || state.selectedSlug !== game.slug) return;
    if (currentOnlineSource(game) !== 'thunderstore') return;

    if (!data.has_thunderstore && data.offline) {
      renderOfflineState(game, 'Thunderstore');  // Can't tell whether it's on Thunderstore without internet
      return;
    }
    if (!data.has_thunderstore) {
      renderThunderstoreUnlinkedState(game);
      return;
    }

    renderThunderstoreCategories();
    const summaryEl = $('thunderstore-count-summary');
    if (summaryEl) {
      summaryEl.textContent = data.total > 0
        ? t('Mostrando {start}–{end} de {total} mods disponibles en Thunderstore', {
            start: data.start_index,
            end: data.end_index,
            total: formatNumber(data.total),
          })
        : t('No se encontraron resultados');
      if (data.saved_at) {
        summaryEl.textContent = t('Sin conexión: lista guardada el {date}. Para instalar mods hace falta internet.', {
          date: new Date(data.saved_at * 1000).toLocaleDateString(window.AT_I18N ? window.AT_I18N.getLocale() : undefined),
        });
      }
    }
    if ($('ts-page-indicator')) $('ts-page-indicator').textContent = `${state.tsPage} / ${state.tsTotalPages}`;
    if ($('ts-prev-page-btn')) $('ts-prev-page-btn').disabled = state.tsPage <= 1;
    if ($('ts-next-page-btn')) $('ts-next-page-btn').disabled = state.tsPage >= state.tsTotalPages;
    renderThunderstoreList();
  }

  async function autoSearchThunderstoreForGame(slug) {
    const game = state.games.find((g) => g.slug === slug);
    if (!game || usesOnlyOtherSources(game)) return null;
    if (state.tsPrefetchCache[slug]) {
      applyThunderstoreResponse(game, state.tsPrefetchCache[slug], state.activeView === 'thunderstore');
      return state.tsPrefetchCache[slug];
    }
    if (state.tsInflight[slug]) {
      return state.tsInflight[slug];
    }

    game._tsSearching = true;
    renderShellAndRail();

    const qs = new URLSearchParams({
      game: slug,
      refresh: '0',
      search: '',
      sort: 'downloads',
      category: 'all',
      page: '1',
      per_page: '20',
      deprecated: '0',
      nsfw: '0',
    });

    const reqPromise = apiGet(`/api/thunderstore/packages?${qs.toString()}`)
      .then((data) => {
        game._tsSearching = false;
        state.tsPrefetchCache[slug] = data;
        applyThunderstoreResponse(game, data, state.activeView === 'thunderstore');
        if (state.selectedSlug === slug && state.activeView === 'mods' && (game.mods_count || 0) > 0 && data.has_thunderstore) {
          loadInstalledMods();
        }
        return data;
      })
      .catch(() => {
        game._tsSearching = false;
        renderShellAndRail();
        return null;
      })
      .finally(() => {
        delete state.tsInflight[slug];
      });

    state.tsInflight[slug] = reqPromise;
    return reqPromise;
  }

  async function loadThunderstorePackages(forceRefresh = false) {
    const game = getSelectedGame();
    if (!game) return;
    renderOnlineSourceSwitcher(game);
    renderNexusSuggestion(game);
    const source = currentOnlineSource(game);
    if (source !== 'thunderstore') {
      await loadOtherSourcePackages(game, source, forceRefresh);
      return;
    }
    renderOnlineSourceHint(source, null);
    state.onlineExtras = null;

    const summaryEl = $('thunderstore-count-summary');
    if (forceRefresh) {
      delete state.tsPrefetchCache[game.slug];
    }

    if (!forceRefresh && isDefaultThunderstoreQuery()) {
      if (state.tsPrefetchCache[game.slug]) {
        applyThunderstoreResponse(game, state.tsPrefetchCache[game.slug], true);
        return;
      }
      if (state.tsInflight[game.slug]) {
        if (summaryEl) summaryEl.textContent = t('Consultando Thunderstore...');
        const inflightData = await withProgress(`Cargando mods de ${game.name} desde Thunderstore...`, () =>
          state.tsInflight[game.slug]
        );
        if (inflightData) {
          applyThunderstoreResponse(game, inflightData, true);
          return;
        }
      }
    }

    if (summaryEl) summaryEl.textContent = t('Consultando Thunderstore...');
    try {
      const qs = new URLSearchParams({
        game: game.slug,
        refresh: forceRefresh ? '1' : '0',
        search: state.tsSearch,
        sort: state.tsSort,
        category: state.tsCategory,
        page: String(state.tsPage),
        per_page: '20',
        deprecated: state.tsDeprecated ? '1' : '0',
        nsfw: state.tsNsfw ? '1' : '0',
      });
      const data = await withProgress(`Cargando mods de ${game.name} desde Thunderstore...`, () =>
        apiGet(`/api/thunderstore/packages?${qs.toString()}`)
      );

      if (isDefaultThunderstoreQuery()) {
        state.tsPrefetchCache[game.slug] = data;
      }
      applyThunderstoreResponse(game, data, true);
    } catch (err) {
      await showListFailure(game, 'Thunderstore', err, t('Error al conectar con Thunderstore'));
    }
  }

  function renderThunderstoreCategories() {
    const menu = $('thunderstore-cat-menu');
    if (!menu) return;
    const items = ['all', ...state.tsCategories];
    menu.innerHTML = items.map((cat) => {
      const label = cat === 'all' ? 'Todas las categorías' : cat;
      const sel = state.tsCategory.toLowerCase() === cat.toLowerCase();
      return `
        <button type="button" data-cat="${escapeHtml(cat)}"
          class="ts-cat-item w-full flex items-center justify-between px-gutter-sm py-gutter-xs rounded ${sel ? 'bg-dark-surface-container-high text-dark-on-surface' : 'text-dark-on-surface-variant hover:bg-dark-surface-container-high hover:text-dark-on-surface'} text-left">
          <span class="font-label text-label-lg truncate">${escapeHtml(label)}</span>
          <span class="material-symbols-outlined text-body-lg text-accent" ${sel ? '' : 'hidden'}>check</span>
        </button>`;
    }).join('');

    menu.querySelectorAll('.ts-cat-item').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.tsCategory = btn.getAttribute('data-cat') || 'all';
        state.tsPage = 1;
        $('thunderstore-cat-label').textContent = state.tsCategory === 'all' ? 'Todas las categorías' : state.tsCategory;
        menu.setAttribute('hidden', '');
        loadThunderstorePackages(false);
      });
    });
  }

  function renderThunderstoreList() {
    const listEl = $('thunderstore-mods-list');
    if (!listEl) return;

    if (state.tsPackages.length === 0) {
      listEl.innerHTML = `
        <div class="p-gutter-xl text-center font-body text-body-md text-dark-on-surface-variant">
          No hay paquetes que coincidan con la búsqueda actual.
        </div>`;
      return;
    }

    listEl.innerHTML = state.tsPackages.map((p) => {
      const iconHtml = p.icon_url
        ? `<img src="/api/mod-icon?url=${encodeURIComponent(p.icon_url)}" alt="" loading="lazy" class="w-full h-full object-cover" onerror="this.parentElement.innerHTML='<span class=\\'material-symbols-outlined text-headline-md\\'>deployed_code</span>'">`
        : `<span class="material-symbols-outlined text-headline-md">deployed_code</span>`;

      const statusChip = p.installed
        ? (p.has_update
          ? `<span class="inline-flex items-center px-gutter-sm py-gutter-xs rounded-full bg-dark-surface-container-highest text-warning font-label text-label-sm">Actualización v${escapeHtml(p.version)}</span>`
          : `<span class="inline-flex items-center px-gutter-sm py-gutter-xs rounded-full bg-success-container text-on-success-container font-label text-label-sm">Instalado</span>`)
        : '';

      const actionBtnClass = p.installed && !p.has_update
        ? 'bg-dark-surface-container-high text-dark-on-surface border border-dark-outline-variant hover:bg-dark-surface-container-highest'
        : 'bg-dark-primary-container text-dark-on-primary-container hover:opacity-90';
      const viaSite = Boolean(state.onlineExtras && state.onlineExtras.download_via_site && p.source === 'nexus');
      const actionLabel = viaSite ? t('Abrir en Nexus') : t(p.has_update ? 'Actualizar' : (p.installed ? 'Reinstalar' : 'Instalar'));
      const siteUrl = viaSite && p.package_url ? `${p.package_url}?tab=files` : '';

      const catChips = (p.categories || []).slice(0, 4).map((c) =>
        `<span class="px-gutter-sm py-0.5 rounded-sm bg-dark-surface-container-high text-label-sm font-label text-dark-on-surface-variant">${escapeHtml(c)}</span>`
      ).join('');

      return `
        <div class="flex items-center justify-between gap-gutter-md px-gutter-md py-gutter-md">
          <div class="flex items-start gap-gutter-md min-w-0">
            <div class="w-12 h-12 rounded bg-dark-surface-container-high border border-dark-outline-variant overflow-hidden flex items-center justify-center text-accent shrink-0">
              ${iconHtml}
            </div>
            <div class="flex flex-col gap-gutter-xs min-w-0">
              <div class="flex flex-wrap items-center gap-gutter-sm">
                <span class="font-title text-title-md text-dark-on-surface">${escapeHtml(p.name)}</span>
                <span class="font-mono text-mono-sm text-dark-on-surface-variant tabular-nums">v${escapeHtml(p.version)}</span>
                ${p.owner ? `<span class="font-body text-body-md text-dark-on-surface-variant">${escapeHtml(t('por {author}', { author: p.owner }))}</span>` : ''}
                ${p.is_pinned ? `<span class="px-gutter-sm py-0.5 rounded-full bg-accent/20 text-dark-primary font-label text-label-sm">${escapeHtml(t('Fijado'))}</span>` : ''}
                ${statusChip}
              </div>
              <p class="font-body text-body-md text-dark-on-surface-variant truncate">${escapeHtml(p.description)}</p>
              <div class="flex flex-wrap items-center gap-gutter-sm">
                ${(p.downloads || p.rating) ? `<span class="font-mono text-mono-sm text-dark-on-surface-variant tabular-nums">↓ ${formatNumber(p.downloads)} • ★ ${formatNumber(p.rating)} • ${escapeHtml(p.date_updated)}</span>` : (p.date_updated ? `<span class="font-mono text-mono-sm text-dark-on-surface-variant tabular-nums">${escapeHtml(p.date_updated)}</span>` : '')}
                ${catChips}
              </div>
            </div>
          </div>

          <div class="flex items-center gap-gutter-sm shrink-0">
            <button type="button" data-info-pkg="${escapeHtml(p.full_name)}"
              class="ts-info-btn inline-flex items-center justify-center px-gutter-md py-gutter-xs rounded bg-dark-surface-container-high text-dark-on-surface border border-dark-outline-variant hover:bg-dark-surface-container-highest transition-colors duration-state-change">
              <span class="font-label text-label-lg">${escapeHtml(t('Versiones / Info'))}</span>
            </button>
            <button type="button" data-install-pkg="${escapeHtml(p.full_name)}" data-site-url="${escapeHtml(siteUrl)}"
              class="ts-install-btn inline-flex items-center justify-center px-gutter-md py-gutter-xs rounded ${actionBtnClass} transition-opacity duration-state-change">
              <span class="font-label text-label-lg">${actionLabel}</span>
            </button>
          </div>
        </div>`;
    }).join('');

    listEl.querySelectorAll('.ts-install-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const siteUrl = btn.getAttribute('data-site-url');
        if (siteUrl) {
          apiPost('/api/open-path', { target: siteUrl }).catch(() => {});
          showToast(t('Pulsa "Mod Manager Download" en Nexus Mods; AT Launcher instalará el mod.'));
          return;
        }
        const fullName = btn.getAttribute('data-install-pkg');
        await installThunderstorePackage(fullName, '');
      });
      if (networkOffline() && !btn.getAttribute('data-site-url')) {  // A saved list: installing needs internet
        btn.disabled = true;
        btn.title = t('Para instalar hace falta internet');
        btn.classList.add('opacity-50', 'cursor-not-allowed');
      }
    });

    listEl.querySelectorAll('.ts-info-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        openModDetailModal(btn.getAttribute('data-info-pkg'));
      });
    });
  }

  async function installThunderstorePackage(fullName, versionNumber = '') {
    const game = getSelectedGame();
    if (!game) return;
    const source = currentOnlineSource(game);
    try {
      const res = await withProgress(`Instalando ${fullName}...`, () =>
        apiPost('/api/mods/online/install', {
          game: game.slug,
          source,
          full_name: fullName,
          version: versionNumber,
        })
      );
      if (res.installed_version) {
        showToast(`Instalado ${fullName} v${res.installed_version}`);
      } else {
        const extra = (res.installed || []).filter((id) => id.toLowerCase() !== String(fullName).toLowerCase());
        showToast(extra.length
          ? t('Instalado {name} (y {deps})', { name: fullName, deps: extra.join(', ') })
          : t('Instalado {name}', { name: fullName }));
      }
      delete state.tsPrefetchCache[game.slug];
      const st = await apiGet('/api/state');
      ingestState(st, true);
      if (state.activeView === 'thunderstore') loadThunderstorePackages(false);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function openModDetailModal(fullName) {
    const game = getSelectedGame();
    if (!game) return;
    const modal = $('mod-detail-modal');
    const body = $('mod-detail-body');
    const title = $('mod-detail-title');
    if (!modal || !body) return;
    title.textContent = fullName;
    body.innerHTML = `<p class="font-mono text-mono-sm text-dark-on-surface-variant">Cargando versiones...</p>`;
    modal.removeAttribute('hidden');

    try {
      const source = currentOnlineSource(game);
      const d = await apiGet(`/api/mods/online/detail?game=${encodeURIComponent(game.slug)}&source=${encodeURIComponent(source)}&full_name=${encodeURIComponent(fullName)}`);
      title.textContent = d.owner ? `${d.name} — por ${d.owner}` : d.name;
      const latestDeps = (d.versions[0]?.dependencies || []);
      const viaSite = Boolean(source === 'nexus' && state.onlineExtras && state.onlineExtras.download_via_site && d.package_url);
      body.innerHTML = `
        <div class="flex items-start gap-gutter-md">
          <div class="w-14 h-14 rounded bg-dark-surface-container-high border border-dark-outline-variant overflow-hidden shrink-0 flex items-center justify-center">
            ${d.icon_url ? `<img src="/api/mod-icon?url=${encodeURIComponent(d.icon_url)}" class="w-full h-full object-cover">` : `<span class="material-symbols-outlined text-headline-lg text-accent">deployed_code</span>`}
          </div>
          <div class="flex flex-col gap-gutter-xs min-w-0 flex-1">
            <p class="font-body text-body-md text-dark-on-surface">${escapeHtml(d.versions[0]?.description || '')}</p>
            ${(d.total_downloads || d.rating) ? `<span class="font-mono text-mono-sm text-dark-on-surface-variant">↓ ${formatNumber(d.total_downloads)} descargas • ★ ${formatNumber(d.rating)} valoraciones</span>` : ''}
            ${d.package_url ? `<button type="button" id="mod-detail-open-web" class="self-start inline-flex items-center gap-1 text-dark-primary font-label text-label-sm hover:underline"><span class="material-symbols-outlined text-body-md">open_in_new</span><span>${escapeHtml(source === 'thunderstore' ? t('Ver en Thunderstore') : t('Abrir página del mod'))}</span></button>` : ''}
          </div>
        </div>
        ${latestDeps.length ? `
          <div class="rounded-md bg-dark-surface-container-low border border-dark-outline-variant p-gutter-sm">
            <span class="font-label text-label-sm text-dark-on-surface-variant">Dependencias incluidas automáticamente (${latestDeps.length}):</span>
            <p class="font-mono text-mono-sm text-dark-on-surface mt-1 break-words">${escapeHtml(latestDeps.join(', '))}</p>
          </div>` : ''}
        <div class="flex flex-col gap-gutter-xs">
          <span class="font-label text-label-lg text-dark-on-surface">Versiones disponibles</span>
          <div class="rounded-md bg-dark-surface-container-low border border-dark-outline-variant divide-y divide-dark-outline-variant">
            ${d.versions.map((v) => `
              <div class="px-gutter-md py-gutter-sm flex items-center justify-between gap-gutter-md">
                <div class="flex flex-col">
                  ${v.file_title ? `<span class="font-body text-body-md text-dark-on-surface">${escapeHtml(v.file_title)}</span>` : ''}
                  <span class="font-mono text-mono-sm text-dark-on-surface">v${escapeHtml(v.version_number)} <span class="text-dark-on-surface-variant">(${escapeHtml(v.file_size_label)})</span></span>
                  ${(v.date_created || v.downloads) ? `<span class="font-mono text-mono-sm text-dark-on-surface-variant">${escapeHtml(v.date_created)}${v.downloads ? ` • ↓ ${formatNumber(v.downloads)}` : ''}</span>` : ''}
                </div>
                <button type="button" data-ver-install="${escapeHtml(v.version_number)}" data-ver-id="${escapeHtml(v.install_id || '')}"
                  class="mod-ver-install-btn px-gutter-md py-gutter-xs rounded bg-dark-primary-container text-dark-on-primary-container font-label text-label-lg hover:opacity-90">
                  ${escapeHtml(viaSite ? t('Abrir en Nexus') : t('Instalar'))}
                </button>
              </div>`).join('')}
          </div>
        </div>`;

      const webBtn = $('mod-detail-open-web');
      if (webBtn) {
        webBtn.addEventListener('click', () => apiPost('/api/open-path', { target: d.package_url }).catch(() => {}));
      }
      body.querySelectorAll('.mod-ver-install-btn').forEach((b) => {
        b.addEventListener('click', async () => {
          modal.setAttribute('hidden', '');
          if (viaSite) {
            apiPost('/api/open-path', { target: `${d.package_url}?tab=files` }).catch(() => {});
            showToast(t('Pulsa "Mod Manager Download" en Nexus Mods; AT Launcher instalará el mod.'));
            return;
          }
          // Nexus rows name their file (variants share version numbers); other sources pick by version
          const id = b.getAttribute('data-ver-id');
          if (id && id !== d.full_name) await installThunderstorePackage(id, '');
          else await installThunderstorePackage(d.full_name, b.getAttribute('data-ver-install'));
        });
      });
    } catch (err) {
      body.innerHTML = `<p class="text-dark-error font-body text-body-md">${escapeHtml(err.message)}</p>`;
    }
  }

  // ---- Config Editor View ----

  async function loadConfigFiles() {
    const game = getSelectedGame();
    if (!game) return;
    try {
      const data = await apiGet(`/api/configs?game=${encodeURIComponent(game.slug)}`);
      state.configFiles = data.files || [];
      state.configDir = data.config_dir || '';
      state.activeConfigFile = '';
      $('config-active-filename').textContent = 'Selecciona un archivo de configuración';
      $('config-editor-pane').setAttribute('hidden', '');
      $('config-empty-state').removeAttribute('hidden');
      renderConfigFileList();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function renderConfigFileList() {
    const list = $('config-file-list');
    if (!list) return;
    const q = ($('config-file-search')?.value || '').trim().toLowerCase();
    const files = state.configFiles.filter((f) => !q || f.toLowerCase().includes(q));

    if (files.length === 0) {
      list.innerHTML = `<p class="px-gutter-sm py-gutter-md font-body text-body-md text-dark-on-surface-variant">Sin archivos .cfg aún</p>`;
      return;
    }

    list.innerHTML = files.map((f) => {
      const active = f === state.activeConfigFile;
      return `
        <button type="button" data-cfg-file="${escapeHtml(f)}" title="${escapeHtml(f)}"
          class="cfg-file-btn w-full text-left px-gutter-sm py-gutter-sm rounded text-body-md font-mono truncate transition-colors duration-state-change ${
            active
              ? 'bg-dark-surface-container-high text-dark-on-surface border border-accent/60'
              : 'text-dark-on-surface-variant hover:bg-dark-surface-container-high hover:text-dark-on-surface'
          }">${escapeHtml(f)}</button>`;
    }).join('');

    list.querySelectorAll('.cfg-file-btn').forEach((btn) => {
      btn.addEventListener('click', () => openConfigFile(btn.getAttribute('data-cfg-file')));
    });
  }

  async function openConfigFile(relPath) {
    const game = getSelectedGame();
    if (!game || !relPath) return;
    try {
      const data = await apiGet(`/api/configs/read?game=${encodeURIComponent(game.slug)}&file=${encodeURIComponent(relPath)}`);
      state.activeConfigFile = data.file;
      state.activeConfigEntries = data.entries || [];
      state.activeConfigRaw = data.raw_text || '';
      state.configPlainMode = !data.is_structured;

      $('config-active-filename').textContent = data.file;
      $('config-empty-state').setAttribute('hidden', '');
      $('config-editor-pane').removeAttribute('hidden');
      renderConfigFileList();
      renderConfigEditorPane();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function renderConfigEditorPane() {
    const structEl = $('config-structured-view');
    const plainEl = $('config-plain-textarea');
    const modeBtnSpan = $('config-plain-mode-btn')?.querySelector('span');

    if (modeBtnSpan) {
      modeBtnSpan.textContent = state.configPlainMode ? 'Modo Visual' : 'Modo Texto Plano';
    }

    if (state.configPlainMode || state.activeConfigEntries.length === 0) {
      structEl.setAttribute('hidden', '');
      plainEl.removeAttribute('hidden');
      plainEl.value = state.activeConfigRaw;
      return;
    }

    plainEl.setAttribute('hidden', '');
    structEl.removeAttribute('hidden');

    const bySection = {};
    state.activeConfigEntries.forEach((e) => {
      if (!bySection[e.section]) bySection[e.section] = [];
      bySection[e.section].push(e);
    });

    structEl.innerHTML = Object.entries(bySection).map(([sec, entries]) => `
      <div class="rounded-md bg-dark-surface-container-low border border-dark-outline-variant p-gutter-md flex flex-col gap-gutter-md">
        <h3 class="font-title text-title-md text-accent border-b border-dark-outline-variant pb-gutter-xs">[${escapeHtml(sec)}]</h3>
        <div class="flex flex-col divide-y divide-dark-outline-variant">
          ${entries.map((e) => {
            const isBool = e.setting_type.toLowerCase() === 'boolean' || e.value === 'true' || e.value === 'false';
            let controlHtml = '';
            if (isBool) {
              const checked = e.value.toLowerCase() === 'true' ? 'checked' : '';
              controlHtml = `<input type="checkbox" data-line-idx="${e.line_index}" data-ctrl="bool" ${checked} class="cfg-input w-5 h-5 rounded-sm bg-dark-surface-container border-dark-outline-variant text-accent focus:ring-0">`;
            } else if (e.acceptable_values && e.acceptable_values.length > 0) {
              controlHtml = `<select data-line-idx="${e.line_index}" data-ctrl="select" class="cfg-input rounded bg-dark-surface-container border border-dark-outline-variant px-gutter-sm py-gutter-xs font-mono text-mono-sm text-dark-on-surface focus:border-accent focus:ring-0">
                ${e.acceptable_values.map((v) => `<option value="${escapeHtml(v)}" ${v === e.value ? 'selected' : ''}>${escapeHtml(v)}</option>`).join('')}
              </select>`;
            } else {
              controlHtml = `<input type="text" data-line-idx="${e.line_index}" data-ctrl="text" value="${escapeHtml(e.value)}" class="cfg-input w-56 rounded bg-dark-surface-container border border-dark-outline-variant px-gutter-sm py-gutter-xs font-mono text-mono-sm text-dark-on-surface focus:border-accent focus:ring-0">`;
            }

            return `
              <div class="py-gutter-sm flex flex-wrap items-center justify-between gap-gutter-md">
                <div class="flex flex-col max-w-xl">
                  <span class="font-label text-label-lg text-dark-on-surface">${escapeHtml(e.key)}</span>
                  ${e.description ? `<span class="font-body text-body-md text-dark-on-surface-variant">${escapeHtml(e.description)}</span>` : ''}
                  ${e.default_value ? `<span class="font-mono text-mono-sm text-dark-on-surface-variant opacity-75">Por defecto: ${escapeHtml(e.default_value)}</span>` : ''}
                </div>
                ${controlHtml}
              </div>`;
          }).join('')}
        </div>
      </div>`).join('');
  }

  // ---- Logs View ----

  function markLogSource(opt) {
    $('logs-source-label').textContent = opt.querySelector('span')?.textContent || '';
    document.querySelectorAll('.logs-source-option').forEach((o) => {
      const sel = o === opt;
      o.classList.toggle('bg-dark-surface-container-high', sel);
      o.classList.toggle('text-dark-on-surface', sel);
      o.classList.toggle('text-dark-on-surface-variant', !sel);
      const chk = o.querySelector('.logs-source-check');
      if (chk) {
        if (sel) chk.removeAttribute('hidden');
        else chk.setAttribute('hidden', '');
      }
    });
  }

  // The first log is the game's mod loader's own (BepInEx LogOutput.log, MelonLoader Latest.log...);
  // Preloader.log is BepInEx's alone
  function syncLogSources(game) {
    const loaderLog = game.loader_log_name || '';
    const isBepInEx = String(game.mod_loader || '').startsWith('bepinex');
    $('logs-source-loader').hidden = !loaderLog;
    $('logs-source-preloader').hidden = !isBepInEx;
    if (loaderLog) $('logs-source-loader-name').textContent = t('{name} (en vivo)', { name: loaderLog });
    const available = [loaderLog ? 'logoutput' : '', isBepInEx ? 'preloader' : '', 'proton'].filter(Boolean);
    if (!available.includes(state.logsSource)) state.logsSource = available[0];
    const current = document.querySelector(`.logs-source-option[data-value="${state.logsSource}"]`);
    if (current) markLogSource(current);
  }

  async function loadLogs() {
    const game = getSelectedGame();
    if (!game) return;
    syncLogSources(game);
    try {
      const data = await apiGet(`/api/logs?game=${encodeURIComponent(game.slug)}&source=${encodeURIComponent(state.logsSource)}`);
      state.logsPath = data.path || '';
      $('logs-file-path').textContent = state.logsPath;
      $('logs-console-output').textContent = data.content || '';
    } catch (err) {
      showToast(err.message, true);
    }
  }

  // ---- Proton & System View ----

  function renderProtonView() {
    const sys = state.system;
    const game = getSelectedGame();
    if (sys) {
      $('sys-os-name').textContent = sys.os_name;
      $('sys-kernel-arch').textContent = sys.kernel_arch;
      $('sys-desktop-session').textContent = sys.desktop_session;
      $('sys-steam-detail').textContent = sys.steam_detail;
      $('sys-steam-root').textContent = sys.steam_root || 'Modo standalone (sin ruta de Steam requerida)';
      $('sys-proton-versions').textContent = sys.proton_versions_label;
      $('sys-data-dir').textContent = sys.is_snap_steam
        ? `${sys.data_dir} (ubicada dentro de ~/snap/steam/common para compatibilidad total con Snap Steam y Proton)`
        : sys.data_dir;
    }

    if (!game) return;
    const platNote = game.is_windows_game
      ? (game.is_local_only ? 'Windows (.exe vía Proton directo)' : 'Windows (vía Proton)')
      : 'Nativo Linux';
    $('proton-game-exec-label').textContent = `${game.name} (${platNote})`;
    $('proton-game-exec-path').textContent = game.exe_path || game.install_dir || 'Ruta no configurada';

    const bepIcon = $('proton-bepinex-icon');
    const bepPath = $('proton-bepinex-path');
    const isBep = (game.mod_loader || 'bepinex').startsWith('bepinex');
    const modFolder = game.mod_folder || '';  // Mod folder loaders (SRML too): nothing to load into the profile
    const cmdEl = $('proton-launch-cmd');
    const introEl = $('proton-launch-intro');
    const proxyDlls = game.proxy_dlls && game.proxy_dlls.length ? game.proxy_dlls : ['winhttp'];
    if (cmdEl) cmdEl.textContent = modFolder ? '%command%' : `WINEDLLOVERRIDES="${proxyDlls.map((d) => `${d}=n,b`).join(';')}" %command%`;
    if (introEl) {
      introEl.textContent = modFolder
        ? t('Este cargador no necesita overrides de Proton: inicia el juego desde AT Launcher para que copie tus mods a la carpeta del juego.')
        : isBep
        ? t('AT Launcher aplica automáticamente winhttp=native,builtin. Si lanzas manualmente desde Steam, puedes copiar esta línea:')
        : t('AT Launcher aplica automáticamente {dlls}=native,builtin y le indica a {loader} la carpeta del perfil. Inicia el juego desde AT Launcher para usar tus mods; esta línea solo activa el override:', {
          dlls: proxyDlls.join(', '),
          loader: game.mod_loader_runtime_label || game.mod_loader_label,
        });
    }
    const rtTitle = $('proton-runtime-title');
    if (rtTitle) {
      rtTitle.textContent = modFolder
        ? t('Carpeta de mods del juego: {folder}', { folder: modFolder })
        : isBep
          ? t('BepInExPack en perfil activo')
          : t('{name} en perfil activo', { name: game.mod_loader_runtime_label || game.mod_loader_label });
    }
    const regTitle = $('proton-reg-title');
    if (regTitle) {
      const dllNames = (game.proxy_dlls || ['winhttp']).map((d) => `${d}.dll`).join(', ');
      regTitle.textContent = isBep || !dllNames
        ? t('Override Proton winhttp (user.reg)')
        : t('Override Proton {dlls} (user.reg)', { dlls: dllNames });
    }
    if (modFolder) {
      bepIcon.textContent = 'folder';
      bepIcon.className = 'material-symbols-outlined text-body-lg text-success shrink-0 icon-filled';
      bepPath.textContent = t('Los mods del perfil se copian a {folder} al iniciar con mods y se quitan al iniciar Vanilla.', { folder: modFolder });
    } else if (game.preloader_ready) {
      bepIcon.textContent = 'check_box';
      bepIcon.className = 'material-symbols-outlined text-body-lg text-success shrink-0 icon-filled';
      bepPath.textContent = `Listo: ${game.preloader_path}`;
    } else {
      bepIcon.textContent = 'warning';
      bepIcon.className = 'material-symbols-outlined text-body-lg text-warning shrink-0';
      bepPath.textContent = isBep
        ? `Pendiente: instala ${game.bepinex_pack_name} desde Thunderstore o Mod local (.zip)`
        : t('Pendiente: {name} se instala sola al iniciar con mods', { name: game.mod_loader_runtime_label || game.mod_loader_label });
    }

    const badge = $('proton-override-badge');
    const desc = $('proton-reg-desc');
    if (!game.is_windows_game) {
      badge.className = 'inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-dark-surface-container-highest text-dark-on-surface';
      badge.innerHTML = `<span class="font-label text-label-sm">NATIVO LINUX</span>`;
      desc.textContent = 'Este juego usa binario nativo de Linux (libdoorstop.so vía LD_PRELOAD); no necesita user.reg.';
    } else if (game.winhttp_active) {
      badge.className = 'inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-success-container text-on-success-container';
      badge.innerHTML = `<span class="font-label text-label-sm">ACTIVO</span><span class="material-symbols-outlined text-label-sm icon-filled">check_box</span>`;
      const dlls = (game.proxy_dlls || ['winhttp']).join(', ');
      desc.textContent = isBep
        ? `Configurado en ${game.user_reg_path} (winhttp=native,builtin). Proton cargará Doorstop automáticamente.`
        : t('Configurado en {path} ({dlls}=native,builtin).', { path: game.user_reg_path, dlls: dlls || '—' });
    } else {
      badge.className = 'inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-dark-surface-container-highest text-warning';
      badge.innerHTML = `<span class="font-label text-label-sm">PENDIENTE</span>`;
      desc.textContent = game.is_local_only
        ? `Prefijo Proton aislado (${game.compatdata_dir}). Pulsa "Aplicar Fix 1-Click" o inicia el juego con mods para crearlo automáticamente.`
        : `Aún no activo en ${game.user_reg_path}. Pulsa "Aplicar Fix 1-Click" para activarlo.`;
    }
  }

  // ---- Settings View ----

  function renderNexusSettings(game) {
    const nx = state.nexus || {};
    const statusEl = $('nexus-account-status');
    if (statusEl) {
      statusEl.textContent = nx.connected
        ? t('Conectada como {name} ({plan})', { name: nx.name || '—', plan: nx.is_premium ? 'Premium' : t('cuenta gratuita') })
        : t('No conectada');
    }
    $('nexus-logout-btn')?.toggleAttribute('hidden', !nx.connected);
    $('nexus-key-row')?.toggleAttribute('hidden', Boolean(nx.connected));
    const dom = $('settings-nexus-domain-input');
    if (dom && document.activeElement !== dom) dom.value = (game && game.nexus_domain) || '';
  }

  function renderSettingsView() {
    const sys = state.system;
    const game = getSelectedGame();
    renderNexusSettings(game);
    if (sys) {
      $('settings-steam-bin-input').value = state.settings?.steam_executable || sys.steam_executable || '';
      const pSelect = $('settings-proton-select');
      if (pSelect) {
        const opts = [`<option value="">Automático (Recomendado)</option>`];
        (sys.proton_versions || []).forEach((p) => {
          const sel = game && game.proton_name === p ? 'selected' : '';
          opts.push(`<option value="${escapeHtml(p)}" ${sel}>${escapeHtml(p)}</option>`);
        });
        pSelect.innerHTML = opts.join('');
      }
    }

    if (!game) return;
    const lSelect = $('settings-loader-select');
    if (lSelect) {
      // A mod folder is saved as folder:<path>; the picker shows "Mod folder" and the path goes in the text field
      const folderPath = loaderFolderPath(game.mod_loader);
      const current = folderPath === null ? game.mod_loader : 'folder';
      lSelect.innerHTML = (game.mod_loader_choices || []).map((c) =>
        `<option value="${escapeHtml(c.id)}" ${c.id === current ? 'selected' : ''}>${escapeHtml(t(c.name))}</option>`).join('');
      showLoaderFolderRow(folderPath !== null, folderPath);
    }
    renderLinuxBuild(game);
    $('settings-game-dir-path').textContent = game.install_dir || t('No configurada');
    $('settings-exe-path').textContent = game.exe_path || t('Auto-detectado al iniciar');
    $('settings-profile-dir-path').textContent = game.profile_dir || '';
    $('settings-extra-args-input').value = game.extra_launch_args || '';
    $('settings-ts-slug-input').value = game.thunderstore_slug || '';
    const langSel = $('settings-lang-select');
    if (langSel && state.settings?.language) langSel.value = state.settings.language;

    const removeBtn = $('settings-remove-game-btn');
    if (removeBtn) {
      if (game.is_custom || game.is_local_only) removeBtn.removeAttribute('hidden');
      else removeBtn.setAttribute('hidden', '');
    }

    const modeLabels = {
      steam_hybrid: t('Steam Híbrido (Recomendado)'),
      steam_cli: t('Steam Directo'),
      proton_direct: game.is_local_only ? t('Directo Proton / Nativo (Local)') : t('Ejecutable Proton / Directo'),
    };
    $('settings-launch-mode-label').textContent = modeLabels[game.launch_mode] || modeLabels.steam_hybrid;
    $('settings-launch-mode-btn').disabled = game.is_local_only;

    document.querySelectorAll('.settings-launch-opt').forEach((opt) => {
      const sel = opt.getAttribute('data-value') === game.launch_mode;
      opt.classList.toggle('bg-dark-surface-container-high', sel);
      opt.classList.toggle('text-dark-on-surface', sel);
      opt.classList.toggle('text-dark-on-surface-variant', !sel);
      const chk = opt.querySelector('.settings-launch-check');
      if (chk) {
        if (sel) chk.removeAttribute('hidden');
        else chk.setAttribute('hidden', '');
      }
    });

    const autofixTitle = $('settings-autofix-title');
    if (autofixTitle) {
      const proxy = game.proxy_dlls && game.proxy_dlls.length ? game.proxy_dlls : ['winhttp'];
      autofixTitle.textContent = proxy.length === 1 && proxy[0] === 'winhttp'
        ? t('Configurar automáticamente winhttp=native,builtin en Proton')
        : t('Configurar automáticamente {dlls}=native,builtin en Proton', { dlls: proxy.join(', ') });
    }
    const toggle = $('settings-autofix-toggle');
    if (toggle) {
      const on = Boolean(game.auto_fix_winhttp);
      toggle.setAttribute('aria-checked', on ? 'true' : 'false');
      toggle.classList.toggle('bg-accent', on);
      toggle.classList.toggle('bg-dark-surface-container-highest', !on);
      const knob = toggle.querySelector('span');
      if (knob) {
        knob.classList.toggle('translate-x-5', on);
        knob.classList.toggle('translate-x-0', !on);
      }
    }

    const consoleToggle = $('settings-bepinex-console-toggle');
    if (consoleToggle) {
      const on = Boolean(game.bepinex_console);
      consoleToggle.setAttribute('aria-checked', on ? 'true' : 'false');
      consoleToggle.classList.toggle('bg-accent', on);
      consoleToggle.classList.toggle('bg-dark-surface-container-highest', !on);
      const knob = consoleToggle.querySelector('span');
      if (knob) {
        knob.classList.toggle('translate-x-5', on);
        knob.classList.toggle('translate-x-0', !on);
      }
    }
  }

  // Steam games: which build to mod (the one Steam installed, Windows through Proton, or native Linux), and for
  // a native build that loads BepInEx, the Steam launch option that brings the mods in
  function nativeSetupStatus(ns) {
    if (ns.last_launch_missed) {
      return t('El último inicio con mods no pasó por esta opción, así que el juego se inició sin mods. Revisa que esté en Steam.');
    }
    if (ns.last_run_ts) {
      const when = new Date(ns.last_run_ts * 1000).toLocaleString();
      return t('Funciona: Steam usó la opción el {date}.', { date: when });
    }
    if (ns.steam_option_set) return t('Steam ya tiene la opción; se comprobará en el próximo inicio con mods.');
    return t('Aún no está en Steam. (Steam guarda sus opciones al cerrarse, así que puede tardar en verse aquí.)');
  }

  function renderLinuxBuild(game) {
    const row = $('settings-linux-build-row');
    const nativeRow = $('settings-native-row');
    if (!row || !nativeRow) return;
    const steamGame = Boolean(game.steam_appid) && !game.is_local_only;
    row.hidden = !steamGame;
    const sel = $('settings-linux-build-select');
    if (sel) sel.value = game.linux_build || '';
    const hint = $('settings-linux-build-hint');
    if (hint) {
      hint.textContent = game.is_windows_game
        ? t('Steam tiene instalada la versión de Windows (se juega con Proton).')
        : t('Steam tiene instalada la versión de Linux.');
    }
    const ns = steamGame ? game.native_setup : null;
    nativeRow.hidden = !ns;
    if (!ns) return;
    $('settings-native-option').textContent = ns.launch_option;
    $('settings-native-status').textContent = nativeSetupStatus(ns);
  }

  // ---- Add Game Modal (Local Executable + Thunderstore Catalog) ----

  function populateAddGameRunners() {
    const sel = $('add-game-runner-select');
    if (!sel) return;
    const protons = state.system?.proton_versions || [];
    const opts = [
      `<option value="auto">Automático (Proton para .exe / Nativo para Linux)</option>`,
      ...protons.map((p) => `<option value="proton:${escapeHtml(p)}">${escapeHtml(p)} (Sin Steam)</option>`),
      `<option value="native">Linux Nativo (.x86_64 / .AppImage / .sh)</option>`,
    ];
    if (state.system?.wine_executable) {
      opts.push(`<option value="wine">Wine del sistema</option>`);
    }
    sel.innerHTML = opts.join('');
  }

  function setAddGameMode(mode) {
    state.addMode = mode === 'catalog' ? 'catalog' : 'local';
    const isLocal = state.addMode === 'local';
    const localTab = $('add-mode-local-tab');
    const catTab = $('add-mode-catalog-tab');

    localTab.className = isLocal
      ? 'py-gutter-sm px-gutter-md rounded bg-dark-primary-container text-dark-on-primary-container font-label text-label-lg transition-colors duration-state-change flex items-center justify-center gap-gutter-xs'
      : 'py-gutter-sm px-gutter-md rounded text-dark-on-surface-variant hover:text-dark-on-surface font-label text-label-lg transition-colors duration-state-change flex items-center justify-center gap-gutter-xs';

    catTab.className = !isLocal
      ? 'py-gutter-sm px-gutter-md rounded bg-dark-primary-container text-dark-on-primary-container font-label text-label-lg transition-colors duration-state-change flex items-center justify-center gap-gutter-xs'
      : 'py-gutter-sm px-gutter-md rounded text-dark-on-surface-variant hover:text-dark-on-surface font-label text-label-lg transition-colors duration-state-change flex items-center justify-center gap-gutter-xs';

    if (isLocal) {
      $('add-local-section').removeAttribute('hidden');
      $('add-catalog-section').setAttribute('hidden', '');
      $('add-runner-row').removeAttribute('hidden');
      $('add-loader-row')?.removeAttribute('hidden');
      $('add-preview-origin-tag').textContent = t('Local • Proton');
      $('add-game-helper-note').textContent = t('✓ Prefijo Proton aislado automático • Ejecución directa • Portada 3:4 y Banner 16:9 automáticos');
    } else {
      $('add-local-section').setAttribute('hidden', '');
      $('add-catalog-section').removeAttribute('hidden');
      $('add-loader-row')?.setAttribute('hidden', '');
      $('add-preview-origin-tag').textContent = 'Thunderstore';
      $('add-game-helper-note').textContent = t('✓ Conecta cualquier comunidad de Thunderstore con su portada oficial 3:4 y banner 16:9');
      renderCatalogQuickChips('');
    }
    scheduleAddCoverPreview();
  }

  function renderCatalogQuickChips(filterText) {
    const box = $('add-community-results');
    if (!box) return;
    const q = filterText.trim().toLowerCase();
    const matches = state.catalog.filter((c) => !q || c.name.toLowerCase().includes(q) || c.slug.includes(q)).slice(0, 14);
    box.innerHTML = matches.map((c) => `
      <button type="button" data-cat-slug="${escapeHtml(c.slug)}" data-cat-name="${escapeHtml(c.name)}" data-cat-appid="${escapeHtml(c.steam_appid)}"
        class="add-cat-chip px-gutter-sm py-gutter-xs rounded-full bg-dark-surface-container-high border border-dark-outline-variant text-label-sm font-label text-dark-on-surface hover:border-accent">
        ${escapeHtml(c.name)}
      </button>`).join('');

    box.querySelectorAll('.add-cat-chip').forEach((chip) => {
      chip.addEventListener('click', () => {
        $('add-game-name-input').value = chip.getAttribute('data-cat-name') || '';
        $('add-game-ts-input').value = chip.getAttribute('data-cat-slug') || '';
        $('add-game-appid-input').value = chip.getAttribute('data-cat-appid') || '';
        scheduleAddCoverPreview();
      });
    });
  }

  function scheduleAddCoverPreview() {
    if (previewDebounce) clearTimeout(previewDebounce);
    previewDebounce = setTimeout(() => {
      const img = $('add-cover-preview-img');
      if (!img) return;
      const title = ($('add-game-name-input')?.value || '').trim();
      const appid = ($('add-game-appid-input')?.value || '').trim();
      const qs = new URLSearchParams();
      if (state.addCustomCoverPath) qs.set('path', state.addCustomCoverPath);
      if (appid) qs.set('appid', appid);
      qs.set('title', title || 'Nuevo Juego');
      img.src = `/api/artwork-preview?${qs.toString()}`;
    }, 280);
  }

  async function inspectLocalPathInModal(pathStr) {
    if (!pathStr) return;
    $('add-local-path-input').value = pathStr;
    try {
      const info = await apiPost('/api/games/inspect-local', { path: pathStr });
      state.addDetectedInstallDir = info.install_dir || '';
      state.addDetectedExePath = info.exe_path || '';
      if (info.name) $('add-game-name-input').value = info.name;
      if (info.thunderstore_slug) $('add-game-ts-input').value = info.thunderstore_slug;
      if (info.artwork_appid) $('add-game-appid-input').value = info.artwork_appid;
      if (info.local_cover_path && !state.addCustomCoverPath) {
        state.addCustomCoverPath = info.local_cover_path;
      }
      const tag = $('add-preview-origin-tag');
      if (tag) tag.textContent = info.is_windows ? 'Local • Proton' : 'Local • Nativo';
      scheduleAddCoverPreview();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function openAddGameModal(defaultMode = 'local') {
    state.addCustomCoverPath = '';
    state.addDetectedInstallDir = '';
    state.addDetectedExePath = '';
    $('add-local-path-input').value = '';
    $('add-game-name-input').value = '';
    $('add-game-ts-input').value = '';
    $('add-game-appid-input').value = '';
    if ($('add-game-loader-select')) $('add-game-loader-select').value = '';
    if ($('add-game-loader-folder-input')) $('add-game-loader-folder-input').value = '';
    if ($('add-loader-folder-row')) $('add-loader-folder-row').hidden = true;
    populateAddGameRunners();
    setAddGameMode(defaultMode);
    $('add-game-modal').removeAttribute('hidden');
  }

  // ---- Profiles Modal ----

  function openProfilesModal() {
    const game = getSelectedGame();
    if (!game) return;
    $('profiles-modal-title').textContent = t('Perfiles — {name}', { name: game.name });
    renderProfilesModalList(game);
    $('profiles-modal').removeAttribute('hidden');
  }

  function renderProfilesModalList(game) {
    const box = $('profiles-list-container');
    if (!box) return;
    box.innerHTML = (game.profiles || ['Default']).map((p) => {
      const isAct = p === game.active_profile;
      return `
        <div class="rounded-md bg-dark-surface-container-low border ${isAct ? 'border-accent' : 'border-dark-outline-variant'} px-gutter-md py-gutter-sm flex items-center justify-between gap-gutter-sm">
          <div class="flex flex-col min-w-0">
            <span class="font-label text-label-lg text-dark-on-surface truncate">${escapeHtml(p)}</span>
            <span class="font-body text-body-md text-dark-on-surface-variant">${escapeHtml(isAct ? t('Perfil activo actual') : t('Perfil aislado'))}</span>
          </div>
          <div class="flex items-center gap-gutter-xs shrink-0">
            ${isAct
              ? `<span class="inline-flex items-center px-gutter-sm py-gutter-xs rounded-full bg-success-container text-on-success-container font-label text-label-sm">${escapeHtml(t('ACTIVO'))}</span>`
              : `<button type="button" data-select-prof="${escapeHtml(p)}" class="prof-select-btn px-gutter-sm py-gutter-xs rounded bg-dark-surface-container-high border border-dark-outline-variant font-label text-label-sm text-dark-on-surface hover:bg-dark-surface-container-highest">${escapeHtml(t('Usar'))}</button>`}
            <button type="button" data-dup-prof="${escapeHtml(p)}" title="Duplicar perfil" class="prof-dup-btn inline-flex items-center justify-center w-8 h-8 rounded text-dark-on-surface-variant hover:bg-dark-surface-container-high hover:text-dark-on-surface">
              <span class="material-symbols-outlined text-body-lg">content_copy</span>
            </button>
            <button type="button" data-ren-prof="${escapeHtml(p)}" title="Renombrar perfil" class="prof-ren-btn inline-flex items-center justify-center w-8 h-8 rounded text-dark-on-surface-variant hover:bg-dark-surface-container-high hover:text-dark-on-surface">
              <span class="material-symbols-outlined text-body-lg">edit</span>
            </button>
            ${(game.profiles || []).length > 1 ? `
              <button type="button" data-del-prof="${escapeHtml(p)}" title="Eliminar perfil" class="prof-del-btn inline-flex items-center justify-center w-8 h-8 rounded text-dark-on-surface-variant hover:bg-dark-surface-container-high hover:text-dark-error">
                <span class="material-symbols-outlined text-body-lg">delete</span>
              </button>` : ''}
          </div>
        </div>`;
    }).join('');

    box.querySelectorAll('.prof-select-btn').forEach((b) => {
      b.addEventListener('click', async () => {
        const res = await apiPost('/api/profiles/select', { game: game.slug, profile: b.getAttribute('data-select-prof') });
        ingestState(res.state, true);
        renderProfilesModalList(getSelectedGame());
        showToast('Perfil activo cambiado');
      });
    });

    box.querySelectorAll('.prof-dup-btn').forEach((b) => {
      b.addEventListener('click', async () => {
        const src = b.getAttribute('data-dup-prof');
        const res = await apiPost('/api/profiles/duplicate', { game: game.slug, source_name: src, new_name: `${src}_copia` });
        ingestState(res.state, true);
        renderProfilesModalList(getSelectedGame());
        showToast(`Perfil duplicado: ${res.profile}`);
      });
    });

    box.querySelectorAll('.prof-ren-btn').forEach((b) => {
      b.addEventListener('click', async () => {
        const oldName = b.getAttribute('data-ren-prof');
        const nextName = window.prompt('Nuevo nombre del perfil:', oldName);
        if (!nextName || nextName.trim() === oldName) return;
        try {
          const res = await apiPost('/api/profiles/rename', { game: game.slug, old_name: oldName, new_name: nextName.trim() });
          ingestState(res.state, true);
          renderProfilesModalList(getSelectedGame());
          showToast(`Perfil renombrado a ${res.profile}`);
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });

    box.querySelectorAll('.prof-del-btn').forEach((b) => {
      b.addEventListener('click', async () => {
        const p = b.getAttribute('data-del-prof');
        try {
          const res = await apiPost('/api/profiles/delete', { game: game.slug, profile: p });
          ingestState(res.state, true);
          renderProfilesModalList(getSelectedGame());
          showToast(`Perfil eliminado: ${p}`);
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });
  }

  // ---- Artwork Customization Helpers ----

  async function pickCustomArtwork(kind) {
    const game = getSelectedGame();
    if (!game) return;
    const chosen = await pickNativePath({
      mode: 'file',
      title: kind === 'cover' ? `Elegir Portada 3:4 para ${game.name}` : `Elegir Banner 16:9 para ${game.name}`,
      filter: 'Imágenes (*.png *.jpg *.jpeg *.webp)|*.png *.jpg *.jpeg *.webp',
    });
    if (!chosen) return;
    const payload = { slug: game.slug };
    if (kind === 'cover') payload.custom_cover_path = chosen;
    else payload.custom_banner_path = chosen;
    const res = await apiPost('/api/games/update', payload);
    ingestState(res.state, true);
    showToast(kind === 'cover' ? 'Portada 3:4 actualizada' : 'Banner 16:9 actualizado');
  }

  async function autoRefreshArtwork() {
    const game = getSelectedGame();
    if (!game) return;
    const res = await withProgress(`Extrayendo portada y banner de ${game.name}...`, () =>
      apiPost('/api/games/update', {
        slug: game.slug,
        custom_cover_path: '',
        custom_banner_path: '',
        refresh_artwork: true,
      })
    );
    ingestState(res.state, true);
    showToast('Portada 3:4 y Banner 16:9 actualizados automáticamente');
  }

  // ---- Event Bindings ----

  function bindEvents() {
    // Left rail navigation
    $('nav-biblioteca')?.addEventListener('click', () => setActiveView('biblioteca'));
    $('nav-mods-instalados')?.addEventListener('click', () => setActiveView('mods'));
    $('nav-thunderstore')?.addEventListener('click', () => setActiveView('thunderstore'));
    $('nav-config')?.addEventListener('click', () => setActiveView('config'));
    $('nav-logs')?.addEventListener('click', () => setActiveView('logs'));
    $('nav-proton')?.addEventListener('click', () => setActiveView('proton'));
    $('nav-settings')?.addEventListener('click', () => setActiveView('settings'));

    $('selected-game-toggle')?.addEventListener('click', () => {
      const menu = $('selected-game-menu');
      const chev = $('selected-game-chevron');
      const open = !menu.hasAttribute('hidden');
      if (open) {
        menu.setAttribute('hidden', '');
        $('selected-game-toggle').setAttribute('aria-expanded', 'false');
        chev?.classList.remove('rotate-180');
      } else {
        menu.removeAttribute('hidden');
        $('selected-game-toggle').setAttribute('aria-expanded', 'true');
        chev?.classList.add('rotate-180');
      }
    });

    $('settings-menu-toggle')?.addEventListener('click', () => {
      const menu = $('settings-menu');
      const chev = $('settings-menu-chevron');
      const open = !menu.hasAttribute('hidden');
      if (open) {
        menu.setAttribute('hidden', '');
        $('settings-menu-toggle').setAttribute('aria-expanded', 'false');
        chev?.classList.remove('rotate-180');
      } else {
        menu.removeAttribute('hidden');
        $('settings-menu-toggle').setAttribute('aria-expanded', 'true');
        chev?.classList.add('rotate-180');
      }
    });

    // Launch buttons (rail + details)
    $('rail-launch-modded-btn')?.addEventListener('click', () => launchSelectedGame(true));
    $('rail-launch-vanilla-btn')?.addEventListener('click', () => launchSelectedGame(false));
    $('detail-launch-modded-btn')?.addEventListener('click', () => launchSelectedGame(true));
    $('detail-launch-vanilla-btn')?.addEventListener('click', () => launchSelectedGame(false));
    $('detail-open-mods-btn')?.addEventListener('click', () => setActiveView('mods'));
    $('detail-open-thunderstore-btn')?.addEventListener('click', () => setActiveView('thunderstore'));
    $('detail-fav-btn')?.addEventListener('click', () => {
      const g = getSelectedGame();
      if (g) toggleFavorite(g.slug);
    });
    $('detail-profiles-btn')?.addEventListener('click', openProfilesModal);
    $('detail-settings-btn')?.addEventListener('click', () => setActiveView('settings'));

    // Detail cover/banner buttons
    $('detail-change-cover-btn')?.addEventListener('click', () => pickCustomArtwork('cover'));
    $('detail-change-banner-btn')?.addEventListener('click', () => pickCustomArtwork('hero'));
    $('detail-refresh-art-btn')?.addEventListener('click', autoRefreshArtwork);

    // Library Tabs & Search
    document.querySelectorAll('.library-tab').forEach((tab) => {
      tab.addEventListener('click', () => {
        state.libraryTab = tab.getAttribute('data-filter') || 'all';
        document.querySelectorAll('.library-tab').forEach((other) => {
          const act = other === tab;
          other.setAttribute('aria-selected', act ? 'true' : 'false');
          other.classList.toggle('border-accent', act);
          other.classList.toggle('text-dark-on-surface', act);
          other.classList.toggle('border-transparent', !act);
          other.classList.toggle('text-dark-on-surface-variant', !act);
        });
        renderBiblioteca();
      });
    });

    $('library-search')?.addEventListener('input', (e) => {
      state.librarySearch = e.target.value || '';
      renderBiblioteca();
    });

    // View Mode Switcher (Cuadrícula / Detalles)
    $('view-mode-btn')?.addEventListener('click', (e) => {
      e.stopPropagation();
      const m = $('view-mode-menu');
      if (m.hasAttribute('hidden')) m.removeAttribute('hidden');
      else m.setAttribute('hidden', '');
    });
    document.querySelectorAll('.view-mode-opt').forEach((btn) => {
      btn.addEventListener('click', () => {
        $('view-mode-menu').setAttribute('hidden', '');
        setLibraryViewMode(btn.getAttribute('data-view-mode'));
      });
    });

    // Filter & Sort Drawer
    const resetAllFilters = () => {
      state.librarySearch = '';
      if ($('library-search')) $('library-search').value = '';
      state.sortOrder = 'recent';
      state.originFilters = [];
      document.querySelectorAll('input[name="sort-order"]').forEach((r) => { r.checked = r.value === 'recent'; });
      document.querySelectorAll('.filter-checkbox').forEach((cb) => { cb.checked = false; });
      const allTab = document.querySelector('.library-tab[data-filter="all"]');
      if (allTab) allTab.click();
      else renderBiblioteca();
    };

    $('filter-sort-btn')?.addEventListener('click', () => $('filter-drawer').removeAttribute('hidden'));
    $('filter-drawer-close')?.addEventListener('click', () => $('filter-drawer').setAttribute('hidden', ''));
    $('filter-drawer-clear')?.addEventListener('click', resetAllFilters);
    $('empty-clear-filters')?.addEventListener('click', resetAllFilters);
    $('empty-add-local-btn')?.addEventListener('click', () => openAddGameModal('local'));

    document.querySelectorAll('input[name="sort-order"]').forEach((r) => {
      r.addEventListener('change', () => {
        if (r.checked) {
          state.sortOrder = r.value;
          renderBiblioteca();
        }
      });
    });
    document.querySelectorAll('.filter-checkbox').forEach((cb) => {
      cb.addEventListener('change', () => {
        state.originFilters = Array.from(document.querySelectorAll('.filter-checkbox:checked')).map((x) => x.value);
        renderBiblioteca();
      });
    });

    // Add Game Modal
    $('add-game-btn')?.addEventListener('click', () => openAddGameModal('local'));
    $('add-game-close')?.addEventListener('click', () => $('add-game-modal').setAttribute('hidden', ''));
    $('add-mode-local-tab')?.addEventListener('click', () => setAddGameMode('local'));
    $('add-mode-catalog-tab')?.addEventListener('click', () => setAddGameMode('catalog'));

    $('add-pick-exe-btn')?.addEventListener('click', async () => {
      const p = await pickNativePath({
        mode: 'file',
        title: 'Seleccionar ejecutable del juego (.exe / Linux)',
        filter: 'Ejecutables (*.exe *.x86_64 *.AppImage *.sh)|*.exe *.x86_64 *.AppImage *.sh',
      });
      if (p) await inspectLocalPathInModal(p);
    });

    $('add-pick-folder-btn')?.addEventListener('click', async () => {
      const p = await pickNativePath({
        mode: 'folder',
        title: 'Seleccionar carpeta del juego local',
      });
      if (p) await inspectLocalPathInModal(p);
    });

    $('add-local-path-input')?.addEventListener('change', (e) => {
      const v = (e.target.value || '').trim();
      if (v) inspectLocalPathInModal(v);
    });

    $('add-pick-custom-cover-btn')?.addEventListener('click', async () => {
      const p = await pickNativePath({
        mode: 'file',
        title: 'Seleccionar imagen de portada 3:4',
        filter: 'Imágenes (*.png *.jpg *.jpeg *.webp)|*.png *.jpg *.jpeg *.webp',
      });
      if (p) {
        state.addCustomCoverPath = p;
        scheduleAddCoverPreview();
      }
    });

    $('add-game-name-input')?.addEventListener('input', scheduleAddCoverPreview);
    $('add-game-appid-input')?.addEventListener('input', scheduleAddCoverPreview);

    $('thunderstore-slug-search')?.addEventListener('input', (e) => {
      renderCatalogQuickChips(e.target.value || '');
    });

    $('thunderstore-search-btn')?.addEventListener('click', async () => {
      const q = ($('thunderstore-slug-search')?.value || '').trim();
      try {
        const res = await withProgress('Buscando comunidades en Thunderstore...', () =>
          apiGet(`/api/thunderstore/communities?q=${encodeURIComponent(q)}`)
        );
        const box = $('add-community-results');
        if (box) {
          box.innerHTML = (res.communities || []).map((c) => `
            <button type="button" data-comm-id="${escapeHtml(c.identifier)}" data-comm-name="${escapeHtml(c.name)}"
              class="comm-res-chip px-gutter-sm py-gutter-xs rounded-full bg-dark-surface-container-high border border-dark-outline-variant text-label-sm font-label text-dark-on-surface hover:border-accent">
              ${escapeHtml(c.name)} <span class="font-mono text-dark-on-surface-variant">(${escapeHtml(c.identifier)})</span>
            </button>`).join('') || `<span class="font-body text-body-md text-dark-on-surface-variant">Sin coincidencias</span>`;

          box.querySelectorAll('.comm-res-chip').forEach((chip) => {
            chip.addEventListener('click', () => {
              $('add-game-name-input').value = chip.getAttribute('data-comm-name') || '';
              $('add-game-ts-input').value = chip.getAttribute('data-comm-id') || '';
              scheduleAddCoverPreview();
            });
          });
        }
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $('add-game-save')?.addEventListener('click', async () => {
      const rawRunner = $('add-game-runner-select')?.value || 'auto';
      let runner = rawRunner;
      let protonName = '';
      if (rawRunner.startsWith('proton:')) {
        runner = 'proton';
        protonName = rawRunner.slice('proton:'.length);
      }
      const typedPath = ($('add-local-path-input')?.value || '').trim();
      const payload = {
        mode: state.addMode,
        name: ($('add-game-name-input')?.value || '').trim(),
        thunderstore_slug: ($('add-game-ts-input')?.value || '').trim(),
        artwork_appid: ($('add-game-appid-input')?.value || '').trim(),
        steam_appid: state.addMode === 'catalog' ? ($('add-game-appid-input')?.value || '').trim() : '',
        exe_path: state.addDetectedExePath || typedPath,
        install_dir: state.addDetectedInstallDir || '',
        runner,
        proton_name: protonName,
        custom_cover_path: state.addCustomCoverPath,
        mod_loader: state.addMode === 'local' ? addGameLoaderId() : '',
      };

      try {
        const res = await withProgress('Añadiendo juego y extrayendo portadas...', () =>
          apiPost('/api/games/add', payload)
        );
        $('add-game-modal').setAttribute('hidden', '');
        ingestState(res.state, false);
        if (res.added_slug) selectGame(res.added_slug);
        showToast('Juego añadido a Biblioteca con su portada');
      } catch (err) {
        showToast(err.message, true);
      }
    });

    // Installed Mods toolbar
    $('mods-go-thunderstore-btn')?.addEventListener('click', () => setActiveView('thunderstore'));
    $('mods-search-input')?.addEventListener('input', (e) => {
      state.modsSearch = e.target.value || '';
      renderInstalledMods();
    });

    $('mods-filter-btn')?.addEventListener('click', (e) => {
      e.stopPropagation();
      const m = $('mods-filter-menu');
      if (m.hasAttribute('hidden')) m.removeAttribute('hidden');
      else m.setAttribute('hidden', '');
    });

    document.querySelectorAll('.mods-filter-option').forEach((opt) => {
      opt.addEventListener('click', () => {
        state.modsFilter = opt.getAttribute('data-value') || 'all';
        $('mods-filter-label').textContent = opt.querySelector('span')?.textContent || 'Todos';
        document.querySelectorAll('.mods-filter-option').forEach((o) => {
          const sel = o === opt;
          o.classList.toggle('bg-dark-surface-container-high', sel);
          o.classList.toggle('text-dark-on-surface', sel);
          o.classList.toggle('text-dark-on-surface-variant', !sel);
          const chk = o.querySelector('.mods-filter-check');
          if (chk) {
            if (sel) chk.removeAttribute('hidden');
            else chk.setAttribute('hidden', '');
          }
        });
        $('mods-filter-menu').setAttribute('hidden', '');
        renderInstalledMods();
      });
    });

    $('mods-enable-all-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      await apiPost('/api/mods/toggle', { game: g.slug, all: true, enabled: true });
      await loadInstalledMods();
    });

    $('mods-disable-all-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      await apiPost('/api/mods/toggle', { game: g.slug, all: true, enabled: false });
      await loadInstalledMods();
    });

    $('mods-update-all-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      try {
        const res = await withProgress('Actualizando mods...', () =>
          apiPost('/api/mods/update', { game: g.slug })
        );
        if (!showUpdateProblems(res)) showToast(`${res.updated_count} mods actualizados correctamente`);
        await loadInstalledMods();
        const st = await apiGet('/api/state');
        ingestState(st, true);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $('mods-add-local-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      const p = await pickNativePath({
        mode: 'file',
        title: `Importar mod local (.zip, .7z, .rar o .dll) para ${g.name}`,
        filter: 'Mods (*.zip *.7z *.rar *.dll)|*.zip *.7z *.rar *.dll',
      });
      if (p) {
        try {
          const res = await withProgress('Importando mod local...', () =>
            apiPost('/api/mods/install-local', { game: g.slug, file_path: p })
          );
          localImportToast(g, res);
          await loadInstalledMods();
          const st = await apiGet('/api/state');
          ingestState(st, true);
        } catch (err) {
          showToast(err.message, true);
        }
      } else {
        $('mods-local-file-fallback')?.click();
      }
    });

    $('mods-local-file-fallback')?.addEventListener('change', async (e) => {
      const file = e.target.files?.[0];
      const g = getSelectedGame();
      if (!file || !g) return;
      const reader = new FileReader();
      reader.onload = async () => {
        const b64 = String(reader.result).split(',')[1] || '';
        try {
          const res = await withProgress(`Importando ${file.name}...`, () =>
            apiPost('/api/mods/install-local', { game: g.slug, file_name: file.name, file_base64: b64 })
          );
          localImportToast(g, res);
          await loadInstalledMods();
          const st = await apiGet('/api/state');
          ingestState(st, true);
        } catch (err) {
          showToast(err.message, true);
        }
      };
      reader.readAsDataURL(file);
      e.target.value = '';
    });

    // Thunderstore toolbar
    $('thunderstore-search-input')?.addEventListener('input', (e) => {
      state.tsSearch = e.target.value || '';
      state.tsPage = 1;
      if (tsSearchDebounce) clearTimeout(tsSearchDebounce);
      tsSearchDebounce = setTimeout(() => loadThunderstorePackages(false), 260);
    });

    $('thunderstore-sort-btn')?.addEventListener('click', (e) => {
      e.stopPropagation();
      const m = $('thunderstore-sort-menu');
      if (m.hasAttribute('hidden')) m.removeAttribute('hidden');
      else m.setAttribute('hidden', '');
    });

    document.querySelectorAll('.ts-sort-option').forEach((opt) => {
      opt.addEventListener('click', () => {
        state.tsSort = opt.getAttribute('data-value') || 'downloads';
        state.tsPage = 1;
        $('thunderstore-sort-label').textContent = opt.querySelector('span')?.textContent || 'Más descargados';
        document.querySelectorAll('.ts-sort-option').forEach((o) => {
          const sel = o === opt;
          o.classList.toggle('bg-dark-surface-container-high', sel);
          o.classList.toggle('text-dark-on-surface', sel);
          o.classList.toggle('text-dark-on-surface-variant', !sel);
          const chk = o.querySelector('.ts-sort-check');
          if (chk) {
            if (sel) chk.removeAttribute('hidden');
            else chk.setAttribute('hidden', '');
          }
        });
        $('thunderstore-sort-menu').setAttribute('hidden', '');
        loadThunderstorePackages(false);
      });
    });

    $('thunderstore-cat-btn')?.addEventListener('click', (e) => {
      e.stopPropagation();
      const m = $('thunderstore-cat-menu');
      if (m.hasAttribute('hidden')) m.removeAttribute('hidden');
      else m.setAttribute('hidden', '');
    });

    $('thunderstore-refresh-btn')?.addEventListener('click', () => loadThunderstorePackages(true));
    $('ts-deprecated-cb')?.addEventListener('change', (e) => {
      state.tsDeprecated = e.target.checked;
      state.tsPage = 1;
      loadThunderstorePackages(false);
    });
    $('ts-nsfw-cb')?.addEventListener('change', (e) => {
      state.tsNsfw = e.target.checked;
      state.tsPage = 1;
      loadThunderstorePackages(false);
    });
    $('ts-prev-page-btn')?.addEventListener('click', () => {
      if (state.tsPage > 1) {
        state.tsPage--;
        loadThunderstorePackages(false);
      }
    });
    $('ts-next-page-btn')?.addEventListener('click', () => {
      if (state.tsPage < state.tsTotalPages) {
        state.tsPage++;
        loadThunderstorePackages(false);
      }
    });

    // Config Editor controls
    $('config-refresh-btn')?.addEventListener('click', loadConfigFiles);
    $('config-folder-btn')?.addEventListener('click', () => {
      if (state.configDir) apiPost('/api/open-path', { target: state.configDir }).catch(() => {});
    });
    $('config-file-search')?.addEventListener('input', renderConfigFileList);
    $('config-plain-mode-btn')?.addEventListener('click', () => {
      if (!state.activeConfigFile) return;
      state.configPlainMode = !state.configPlainMode;
      renderConfigEditorPane();
    });
    $('config-save-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g || !state.activeConfigFile) return;
      try {
        if (state.configPlainMode || state.activeConfigEntries.length === 0) {
          const raw = $('config-plain-textarea').value;
          await apiPost('/api/configs/save', { game: g.slug, file: state.activeConfigFile, mode: 'plain', raw_text: raw });
          state.activeConfigRaw = raw;
        } else {
          const updates = [];
          document.querySelectorAll('.cfg-input').forEach((el) => {
            const idx = Number(el.getAttribute('data-line-idx'));
            const ctrl = el.getAttribute('data-ctrl');
            const val = ctrl === 'bool' ? (el.checked ? 'true' : 'false') : el.value;
            updates.push({ line_index: idx, value: val });
          });
          await apiPost('/api/configs/save', { game: g.slug, file: state.activeConfigFile, mode: 'structured', entries: updates });
          await openConfigFile(state.activeConfigFile);
        }
        showToast(`Configuración guardada: ${state.activeConfigFile}`);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    // Logs controls
    $('logs-source-btn')?.addEventListener('click', (e) => {
      e.stopPropagation();
      const m = $('logs-source-menu');
      if (m.hasAttribute('hidden')) m.removeAttribute('hidden');
      else m.setAttribute('hidden', '');
    });
    document.querySelectorAll('.logs-source-option').forEach((opt) => {
      opt.addEventListener('click', () => {
        state.logsSource = opt.getAttribute('data-value') || 'logoutput';
        markLogSource(opt);
        $('logs-source-menu').setAttribute('hidden', '');
        loadLogs();
      });
    });
    $('logs-copy-btn')?.addEventListener('click', () => {
      navigator.clipboard?.writeText($('logs-console-output')?.textContent || '').catch(() => {});
      showToast('Log copiado al portapapeles');
    });
    $('logs-folder-btn')?.addEventListener('click', () => {
      if (state.logsPath) apiPost('/api/open-path', { target: state.logsPath }).catch(() => {});
    });
    $('logs-refresh-btn')?.addEventListener('click', () => {
      loadLogs();
      showToast('Registros actualizados');
    });

    // Proton view actions
    $('proton-apply-fix-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      try {
        const res = await withProgress('Configurando prefijo Proton y winhttp=native,builtin...', () =>
          apiPost('/api/proton/fix', { game: g.slug, action: 'apply' })
        );
        ingestState(res.state, true);
        showToast(res.message);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $('proton-remove-fix-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      try {
        const res = await apiPost('/api/proton/fix', { game: g.slug, action: 'remove' });
        ingestState(res.state, true);
        showToast(res.message);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $('proton-copy-launch-btn')?.addEventListener('click', () => {
      navigator.clipboard?.writeText($('proton-launch-cmd')?.textContent || '').catch(() => {});
      showToast('Parámetros de lanzamiento copiados');
    });

    $('proton-install-integration-btn')?.addEventListener('click', async () => {
      try {
        const res = await apiPost('/api/desktop-integration');
        showToast(res.message);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    // Settings view actions
    $('settings-gen-code-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      try {
        const res = await withProgress('Subiendo perfil y generando código Thunderstore...', () =>
          apiPost('/api/profiles/export-code', { game: g.slug })
        );
        $('settings-exported-code-display').textContent = `Código generado (copiado al portapapeles): ${res.code}`;
        navigator.clipboard?.writeText(res.code).catch(() => {});
        showToast(`Código copiado: ${res.code}`);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $('settings-save-r2z-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      const p = await pickNativePath({
        mode: 'save',
        title: 'Guardar perfil como archivo .r2z',
        default_name: `${g.slug}-${g.active_profile}.r2z`,
        filter: 'Perfil r2modman (*.r2z)|*.r2z',
      });
      if (p) {
        try {
          const res = await apiPost('/api/profiles/save-r2z', { game: g.slug, file_path: p });
          showToast(`Perfil guardado en ${res.saved_path}`);
        } catch (err) {
          showToast(err.message, true);
        }
      } else {
        window.location.href = `/api/profiles/export-r2z?game=${encodeURIComponent(g.slug)}`;
      }
    });

    const handleImportCode = async (codeStr) => {
      const g = getSelectedGame();
      if (!g || !codeStr) return;
      try {
        const res = await withProgress(`Importando perfil ${codeStr}...`, () =>
          apiPost('/api/profiles/import-code', { game: g.slug, code: codeStr })
        );
        ingestState(res.state, true);
        showToast(`Perfil '${res.profile}' importado (${res.installed_count} mods)`);
      } catch (err) {
        showToast(err.message, true);
      }
    };

    $('settings-import-code-btn')?.addEventListener('click', () => {
      handleImportCode(($('settings-import-code-input')?.value || '').trim());
    });

    const triggerImportR2z = async () => {
      const g = getSelectedGame();
      if (!g) return;
      const p = await pickNativePath({
        mode: 'file',
        title: 'Seleccionar archivo de perfil .r2z',
        filter: 'Perfil r2modman (*.r2z *.zip)|*.r2z *.zip',
      });
      if (p) {
        try {
          const res = await withProgress('Importando archivo .r2z...', () =>
            apiPost('/api/profiles/import-r2z', { game: g.slug, file_path: p })
          );
          ingestState(res.state, true);
          $('profiles-modal')?.setAttribute('hidden', '');
          showToast(`Perfil '${res.profile}' importado (${res.installed_count} mods)`);
        } catch (err) {
          showToast(err.message, true);
        }
      } else {
        $('settings-r2z-file-fallback')?.click();
      }
    };

    $('settings-open-r2z-btn')?.addEventListener('click', triggerImportR2z);
    $('settings-r2z-file-fallback')?.addEventListener('change', (e) => {
      const file = e.target.files?.[0];
      const g = getSelectedGame();
      if (!file || !g) return;
      const reader = new FileReader();
      reader.onload = async () => {
        const b64 = String(reader.result).split(',')[1] || '';
        try {
          const res = await withProgress(`Importando ${file.name}...`, () =>
            apiPost('/api/profiles/import-r2z', { game: g.slug, file_base64: b64 })
          );
          ingestState(res.state, true);
          $('profiles-modal')?.setAttribute('hidden', '');
          showToast(`Perfil '${res.profile}' importado (${res.installed_count} mods)`);
        } catch (err) {
          showToast(err.message, true);
        }
      };
      reader.readAsDataURL(file);
      e.target.value = '';
    });

    $('settings-launch-mode-btn')?.addEventListener('click', (e) => {
      e.stopPropagation();
      const g = getSelectedGame();
      if (g && g.is_local_only) return;
      const m = $('settings-launch-mode-menu');
      if (m.hasAttribute('hidden')) m.removeAttribute('hidden');
      else m.setAttribute('hidden', '');
    });

    document.querySelectorAll('.settings-launch-opt').forEach((opt) => {
      opt.addEventListener('click', async () => {
        const g = getSelectedGame();
        if (!g) return;
        const val = opt.getAttribute('data-value');
        $('settings-launch-mode-menu').setAttribute('hidden', '');
        const res = await apiPost('/api/games/update', { slug: g.slug, launch_mode: val });
        ingestState(res.state, true);
        showToast('Modo de lanzamiento actualizado');
      });
    });

    $('settings-linux-build-select')?.addEventListener('change', async (e) => {
      const g = getSelectedGame();
      if (!g) return;
      const label = e.target.selectedOptions[0]?.textContent || e.target.value;
      try {
        const res = await apiPost('/api/games/update', { slug: g.slug, linux_build: e.target.value });
        ingestState(res.state, true);
        showToast(t('Versión del juego en Linux: {name}', { name: label }));
      } catch (err) {
        e.target.value = g.linux_build || '';
        showToast(err.message, true);
      }
    });

    $('settings-native-copy')?.addEventListener('click', () => {
      navigator.clipboard?.writeText($('settings-native-option')?.textContent || '').catch(() => {});
      showToast(t('Opción de lanzamiento copiada'));
    });

    async function saveGameLoader(loaderId, label) {
      const g = getSelectedGame();
      if (!g) return;
      const prev = g.mod_loader;
      try {
        const res = await apiPost('/api/games/update', { slug: g.slug, mod_loader: loaderId });
        delete state.tsPrefetchCache[g.slug];
        ingestState(res.state, true);
        const saved = loaderFolderPath(getSelectedGame()?.mod_loader);
        if (saved !== null && $('settings-loader-folder-input')) $('settings-loader-folder-input').value = saved;
        showToast(t('Cargador de mods: {name}', { name: label }));
      } catch (err) {
        const sel = $('settings-loader-select');
        if (sel) sel.value = loaderFolderPath(prev) === null ? prev : 'folder';
        showLoaderFolderRow(loaderFolderPath(prev) !== null, loaderFolderPath(prev));
        showToast(err.message, true);
      }
    }

    $('settings-loader-select')?.addEventListener('change', async (e) => {
      if (e.target.value === 'folder') {
        // Nothing is saved until the folder is given
        const g = getSelectedGame();
        showLoaderFolderRow(true, loaderFolderPath(g?.mod_loader) ?? 'Mods');
        $('settings-loader-folder-input')?.focus();
        return;
      }
      showLoaderFolderRow(false, null);
      await saveGameLoader(e.target.value, e.target.selectedOptions[0]?.textContent || e.target.value);
    });

    const saveLoaderFolder = async () => {
      const path = ($('settings-loader-folder-input')?.value || '').trim();
      if (!path) {
        showToast(t('Escribe la carpeta del juego donde van los mods (ej. Mods).'), true);
        return;
      }
      await saveGameLoader(`folder:${path}`, t('Carpeta de mods ({path})', { path }));
    };
    $('settings-loader-folder-save')?.addEventListener('click', saveLoaderFolder);
    $('settings-loader-folder-input')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') saveLoaderFolder();
    });

    $('add-game-loader-select')?.addEventListener('change', (e) => {
      const row = $('add-loader-folder-row');
      if (row) row.hidden = e.target.value !== 'folder';
    });

    $('settings-proton-select')?.addEventListener('change', async (e) => {
      const g = getSelectedGame();
      if (!g) return;
      const res = await apiPost('/api/games/update', { slug: g.slug, proton_name: e.target.value });
      ingestState(res.state, true);
      showToast('Versión de Proton guardada');
    });

    $('network-retry-btn')?.addEventListener('click', () => checkNetwork(true));
    $('network-offline-off-btn')?.addEventListener('click', () => setOfflineMode(false));
    $('settings-offline-toggle')?.addEventListener('click', () => setOfflineMode(!(state.network && state.network.offline_mode)));

    $('settings-autofix-toggle')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      const next = !g.auto_fix_winhttp;
      const res = await apiPost('/api/games/update', { slug: g.slug, auto_fix_winhttp: next });
      ingestState(res.state, true);
    });

    $('settings-bepinex-console-toggle')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      const next = !g.bepinex_console;
      const res = await apiPost('/api/games/update', { slug: g.slug, bepinex_console: next });
      ingestState(res.state, true);
      showToast(next ? t('Consola externa de BepInEx activada') : t('Consola externa de BepInEx ocultada'));
    });

    $('settings-save-args-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      const val = ($('settings-extra-args-input')?.value || '').trim();
      const res = await apiPost('/api/games/update', { slug: g.slug, extra_launch_args: val });
      ingestState(res.state, true);
      showToast('Parámetros adicionales guardados');
    });

    $('nexus-suggestion-link-btn')?.addEventListener('click', () => answerNexusSuggestion(true));
    $('nexus-suggestion-dismiss-btn')?.addEventListener('click', () => answerNexusSuggestion(false));

    $('settings-save-nexus-domain-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      const val = ($('settings-nexus-domain-input')?.value || '').trim();
      try {
        const res = await apiPost('/api/games/update', { slug: g.slug, nexus_domain: val });
        ingestState(res.state, true);
        const saved = (getSelectedGame() || {}).nexus_domain || '';
        showToast(saved ? t('Dominio de Nexus Mods: {domain}', { domain: saved }) : t('Nexus Mods desvinculado de este juego'));
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $('nexus-connect-btn')?.addEventListener('click', async () => {
      const input = $('nexus-api-key-input');
      const key = (input && input.value ? input.value : '').trim();
      if (!key) return;
      try {
        const acc = await withProgress(t('Comprobando la clave con Nexus Mods...'), () => apiPost('/api/nexus/account', { api_key: key }));
        if (input) input.value = '';
        state.nexus = acc;
        renderNexusSettings(getSelectedGame());
        showToast(t('Conectado a Nexus Mods como {name}', { name: acc.name || '—' }));
      } catch (err) {
        showToast(err.message, true);
      }
    });
    $('nexus-api-key-input')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') $('nexus-connect-btn')?.click();
    });
    $('nexus-logout-btn')?.addEventListener('click', async () => {
      try {
        state.nexus = await apiPost('/api/nexus/logout', {});
        renderNexusSettings(getSelectedGame());
        showToast(t('Cuenta de Nexus Mods desconectada'));
      } catch (err) {
        showToast(err.message, true);
      }
    });
    $('nexus-api-keys-link')?.addEventListener('click', () => {
      const url = (state.nexus && state.nexus.api_keys_url) || 'https://www.nexusmods.com/settings/api-keys';
      apiPost('/api/open-path', { target: url }).catch(() => {});
    });
    $('nexus-register-nxm-btn')?.addEventListener('click', async () => {
      try {
        const res = await apiPost('/api/nexus/register-nxm', {});
        showToast(t(res.message || 'Listo'));
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $('settings-save-ts-slug-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      const val = ($('settings-ts-slug-input')?.value || '').trim().toLowerCase();
      delete state.tsPrefetchCache[g.slug];
      const res = await apiPost('/api/games/update', { slug: g.slug, thunderstore_slug: val });
      ingestState(res.state, true);
      showToast(val ? `Comunidad Thunderstore vinculada: ${val}` : 'Comunidad Thunderstore desvinculada');
    });

    $('settings-change-gamedir-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      const p = await pickNativePath({ mode: 'folder', title: `Seleccionar carpeta de ${g.name}` });
      if (!p) return;
      const res = await apiPost('/api/games/update', { slug: g.slug, game_dir: p });
      ingestState(res.state, true);
      showToast('Carpeta del juego actualizada');
    });

    $('settings-change-exe-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      const p = await pickNativePath({
        mode: 'file',
        title: `Seleccionar ejecutable de ${g.name}`,
        filter: 'Ejecutables (*.exe *.x86_64 *.AppImage *.sh)|*.exe *.x86_64 *.AppImage *.sh',
      });
      if (!p) return;
      const res = await apiPost('/api/games/update', { slug: g.slug, exe_path: p });
      ingestState(res.state, true);
      showToast('Ejecutable del juego actualizado');
    });

    $('settings-pick-cover-btn')?.addEventListener('click', () => pickCustomArtwork('cover'));
    $('settings-pick-banner-btn')?.addEventListener('click', () => pickCustomArtwork('hero'));
    $('settings-auto-art-btn')?.addEventListener('click', autoRefreshArtwork);

    $('settings-open-gamedir-btn')?.addEventListener('click', () => {
      const g = getSelectedGame();
      if (g && g.install_dir) apiPost('/api/open-path', { target: g.install_dir }).catch(() => {});
    });
    $('settings-open-profiledir-btn')?.addEventListener('click', () => {
      const g = getSelectedGame();
      if (g && g.profile_dir) apiPost('/api/open-path', { target: g.profile_dir }).catch(() => {});
    });

    $('settings-save-steam-btn')?.addEventListener('click', async () => {
      const val = ($('settings-steam-bin-input')?.value || '').trim();
      const res = await apiPost('/api/settings/update', { steam_executable: val });
      ingestState(res.state, true);
      showToast('Ruta de Steam guardada');
    });

    $('settings-clean-doorstop-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      try {
        const res = await apiPost('/api/maintenance/clean-doorstop', { game: g.slug });
        showToast(res.message);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $('settings-clear-cache-btn')?.addEventListener('click', async () => {
      try {
        const res = await apiPost('/api/maintenance/clear-cache', {});
        showToast(res.message);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    $('settings-remove-game-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      if (!g) return;
      const res = await apiPost('/api/games/remove', { slug: g.slug });
      ingestState(res.state, false);
      setActiveView('biblioteca');
      showToast(`${g.name} quitado de la biblioteca (archivos intactos)`);
    });

    // Profiles Modal
    $('open-profiles-btn')?.addEventListener('click', openProfilesModal);
    $('profiles-modal-close')?.addEventListener('click', () => $('profiles-modal').setAttribute('hidden', ''));
    $('profile-create-btn')?.addEventListener('click', async () => {
      const g = getSelectedGame();
      const name = ($('profile-create-input')?.value || '').trim();
      if (!g || !name) return;
      const res = await apiPost('/api/profiles/create', { game: g.slug, name });
      $('profile-create-input').value = '';
      ingestState(res.state, true);
      renderProfilesModalList(getSelectedGame());
      showToast(`Perfil creado: ${res.profile}`);
    });
    $('profile-modal-import-code-btn')?.addEventListener('click', async () => {
      const code = ($('profile-modal-code-input')?.value || '').trim();
      await handleImportCode(code);
      $('profile-modal-code-input').value = '';
      renderProfilesModalList(getSelectedGame());
    });
    $('profile-modal-import-r2z-btn')?.addEventListener('click', triggerImportR2z);

    // Mod Detail Modal & Info Modal
    $('mod-detail-close')?.addEventListener('click', () => $('mod-detail-modal').setAttribute('hidden', ''));
    $('open-info-btn')?.addEventListener('click', () => $('info-modal').removeAttribute('hidden'));
    $('info-modal-close')?.addEventListener('click', () => $('info-modal').setAttribute('hidden', ''));

    // Language switching (Info modal + Settings view)
    const changeLanguage = async (lang) => {
      if (state.settings) state.settings.language = lang;
      if (window.AT_I18N) window.AT_I18N.applyLanguage(lang);
      const chosenName = (window.AT_I18N && window.AT_I18N.getLanguageLabel(lang)) || lang;
      renderShellAndRail();
      renderBiblioteca();
      if (state.activeView === 'mods') renderInstalledMods();
      if (state.activeView === 'thunderstore') {
        renderThunderstoreCategories();
        renderThunderstoreList();
      }
      if (state.activeView === 'config') renderConfigEditorPane();
      if (state.activeView === 'proton') renderProtonView();
      if (state.activeView === 'settings') renderSettingsView();
      await apiPost('/api/settings/update', { language: lang }).catch(() => {});
      showToast(t('Idioma cambiado a {name}', { name: chosenName }));
    };

    $('info-lang-btn')?.addEventListener('click', (e) => {
      e.stopPropagation();
      const m = $('info-lang-menu');
      if (m.hasAttribute('hidden')) m.removeAttribute('hidden');
      else m.setAttribute('hidden', '');
    });
    document.querySelectorAll('.info-lang-option').forEach((opt) => {
      opt.addEventListener('click', async () => {
        const lang = opt.getAttribute('data-lang') || 'es';
        $('info-lang-menu').setAttribute('hidden', '');
        await changeLanguage(lang);
      });
    });
    $('settings-lang-select')?.addEventListener('change', async (e) => {
      await changeLanguage(e.target.value || 'es');
    });

    // Toast close
    $('update-toast-close')?.addEventListener('click', () => {
      if (toastTimer) clearTimeout(toastTimer);
      $('update-complete-toast')?.setAttribute('hidden', '');
    });

    // Close popovers & modals on outside click or Escape
    document.addEventListener('click', (e) => {
      const popovers = [
        ['view-mode-wrapper', 'view-mode-menu'],
        ['mods-filter-wrapper', 'mods-filter-menu'],
        ['thunderstore-sort-wrapper', 'thunderstore-sort-menu'],
        ['thunderstore-cat-wrapper', 'thunderstore-cat-menu'],
        ['logs-source-wrapper', 'logs-source-menu'],
        ['settings-launch-mode-wrapper', 'settings-launch-mode-menu'],
        ['info-lang-wrapper', 'info-lang-menu'],
      ];
      popovers.forEach(([wrapId, menuId]) => {
        const w = $(wrapId);
        const m = $(menuId);
        if (w && m && !w.contains(e.target)) m.setAttribute('hidden', '');
      });

      const backdropModals = [
        ['add-game-modal', 'add-game-dialog-card'],
        ['profiles-modal', 'profiles-dialog-card'],
        ['mod-detail-modal', 'mod-detail-card'],
        ['info-modal', 'info-dialog-card'],
      ];
      backdropModals.forEach(([modId, cardId]) => {
        const mod = $(modId);
        const card = $(cardId);
        if (mod && !mod.hasAttribute('hidden') && e.target === mod && card && !card.contains(e.target)) {
          mod.setAttribute('hidden', '');
        }
      });
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        ['add-game-modal', 'profiles-modal', 'mod-detail-modal', 'info-modal', 'filter-drawer'].forEach((id) => {
          $(id)?.setAttribute('hidden', '');
        });
      }
    });
  }

  // ---- Server events (mods installed from nxm:// links) ----
  let eventsLastId = 0;
  let eventsPrimed = false; // This tab has polled before (sessionStorage survives reloads, not new tabs)
  try {
    const saved = sessionStorage.getItem('at-events-last');
    if (saved !== null) {
      eventsLastId = Number(saved) || 0;
      eventsPrimed = true;
    }
  } catch (_) {}
  let eventsTimer = null;
  let nxmRunning = 0;

  async function pollEvents() {
    try {
      const res = await apiGet(`/api/events?since=${eventsLastId}`);
      if ((res.last_id || 0) < eventsLastId) {
        eventsLastId = 0; // The app restarted: its numbering did too
        return;
      }
      const fresh = eventsPrimed;
      eventsPrimed = true;
      for (const ev of res.events || []) {
        eventsLastId = Math.max(eventsLastId, ev.id);
        if (!fresh && Date.now() / 1000 - (ev.time || 0) > 30) continue; // Old news for a new tab
        if (ev.kind === 'nxm_start') {
          nxmRunning += 1;
          startProgressPolling();
        } else if (ev.kind === 'nxm' && nxmRunning > 0) {
          nxmRunning -= 1;
          if (!nxmRunning) stopProgressPolling();
        }
        showToast(ev.key ? t(ev.key, ev.params || {}) : t(ev.message), Boolean(ev.error));
        if (ev.kind === 'nxm' && !ev.error) {
          const st = await apiGet('/api/state');
          ingestState(st, true);
          if (ev.slug && ev.slug !== state.selectedSlug) selectGame(ev.slug, { openMods: true });
          else if (state.activeView === 'mods') loadInstalledMods();
          else if (state.activeView === 'thunderstore') loadThunderstorePackages(false);
        }
      }
      try {
        sessionStorage.setItem('at-events-last', String(eventsLastId));
      } catch (_) {}
    } catch (_) {}
  }

  function startEventPolling() {
    if (eventsTimer) return;
    pollEvents();
    eventsTimer = setInterval(pollEvents, 2000);
  }

  // ---- Bootstrap ----

  async function bootstrap() {
    bindEvents();
    try {
      const fullState = await apiGet('/api/state');
      const params = new URLSearchParams(window.location.search);
      const qGame = params.get('game');
      const ror2mm = params.get('ror2mm');

      ingestState(fullState, false);
      startEventPolling();
      if (qGame && state.games.some((g) => g.slug === qGame)) {
        selectGame(qGame);
      } else if (state.selectedSlug) {
        autoSearchThunderstoreForGame(state.selectedSlug);
      }

      if (ror2mm) {
        try {
          const res = await withProgress('Instalando mod desde enlace Thunderstore (ror2mm://)...', () =>
            apiPost('/api/ror2mm', { uri: ror2mm, game: state.selectedSlug })
          );
          const nextState = await apiGet('/api/state');
          ingestState(nextState, true);
          selectGame(res.game, { openMods: true });
          showToast(`Instalado ${res.mod} v${res.version}`);
        } catch (err) {
          showToast(err.message, true);
        }
      }
    } catch (err) {
      showToast(`Error iniciando AT Launcher: ${err.message}`, true);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootstrap);
  } else {
    bootstrap();
  }
})();
