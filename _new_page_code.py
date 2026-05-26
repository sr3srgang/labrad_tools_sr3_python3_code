

def _setup_configure_helpers(ctx):
    def _get_draft_setting(key, setting_name):
        cfg = ctx.draft_config
        ps = cfg.get('plot_settings', {}) if isinstance(cfg, dict) else {}
        per_key = ps.get(key, {}) if isinstance(ps, dict) else {}
        if setting_name in per_key:
            return per_key[setting_name]
        return PLOT_DEFAULTS.get(key, {}).get(setting_name)
    ctx._get_draft_setting = _get_draft_setting

    def _set_draft_setting(key, setting_name, value):
        cfg = ctx.draft_config
        if not isinstance(cfg, dict):
            return
        if 'plot_settings' not in cfg:
            cfg['plot_settings'] = {}
        ps = cfg['plot_settings']
        if not isinstance(ps, dict):
            return
        if key not in ps:
            ps[key] = {}
        ps[key][setting_name] = value
    ctx._set_draft_setting = _set_draft_setting

    def _build_cfg_tab_bar():
        el = ctx.cfg_tab_bar_el
        if el is None:
            return
        el.clear()
        with el:
            for name, key in [('Layout', 'layout'), ('Labels', 'labels'), ('Style', 'style')]:
                is_active = ctx.cfg_active_tab == key
                btn = ui.element('button').classes(
                    'cfg-tab-btn cfg-tab-btn-active' if is_active else 'cfg-tab-btn')
                btn.on('click', lambda _, k=key: ctx._select_cfg_tab(k))
                with btn:
                    ui.label(name)
    ctx._build_cfg_tab_bar = _build_cfg_tab_bar

    def _select_cfg_tab(key):
        ctx.cfg_active_tab = key
        for k, el in ctx.cfg_section_els.items():
            el.visible = (k == key)
        _build_cfg_tab_bar()
    ctx._select_cfg_tab = _select_cfg_tab

    def _global_lim_row(key, sn, label):
        per_key = ctx.draft_config.get('plot_settings', {}).get(key, {})
        cur = per_key.get(sn)
        lo_val = cur[0] if isinstance(cur, list) else None
        hi_val = cur[1] if isinstance(cur, list) else None
        with ui.row().classes('items-center gap-1').style('margin-top:2px;'):
            ui.label(label + ':').style(
                'font-size:11px;color:var(--cc-text-muted);min-width:22px;')

            def on_lo(e, k=key, s=sn):
                ps = ctx.draft_config.setdefault('plot_settings', {})
                per = ps.setdefault(k, {})
                lst = list(per[s]) if isinstance(per.get(s), list) else [None, None]
                lst[0] = e.value
                per[s] = lst if any(v is not None for v in lst) else None

            def on_hi(e, k=key, s=sn):
                ps = ctx.draft_config.setdefault('plot_settings', {})
                per = ps.setdefault(k, {})
                lst = list(per[s]) if isinstance(per.get(s), list) else [None, None]
                lst[1] = e.value
                per[s] = lst if any(v is not None for v in lst) else None

            ui.number(value=lo_val, format='%.4g', on_change=on_lo,
                      label='min').classes('w-24').props('dense clearable')
            ui.number(value=hi_val, format='%.4g', on_change=on_hi,
                      label='max').classes('w-24').props('dense clearable')
    ctx._global_lim_row = _global_lim_row

    def _plot_lim_row(tab_idx, plot_idx, setting_name, label):
        plot_item = ctx.draft_config['tabs'][tab_idx]['plots'][plot_idx]
        key = plot_item.get('key', '')
        if setting_name not in plot_item:
            mode = 'global'
            cur = None
        elif plot_item[setting_name] is None:
            mode = 'auto'
            cur = None
        else:
            mode = 'custom'
            cur = plot_item[setting_name]
        global_val = _get_draft_setting(key, setting_name)
        fallback = list(global_val) if isinstance(global_val, list) else [None, None]
        with ui.row().classes('items-center gap-1').style(
                'padding-left:22px;margin-top:2px;'):
            ui.label(label + ':').style(
                'font-size:11px;color:var(--cc-text-muted);min-width:40px;text-align:right;')
            inputs_row = ui.row().classes('items-center gap-1')

            def on_mode(v, ti=tab_idx, pi=plot_idx, sn=setting_name,
                        fb=fallback, _ir=inputs_row):
                plots = ctx.draft_config['tabs'][ti]['plots']
                if v == 'global':
                    plots[pi].pop(sn, None)
                    _ir.visible = False
                elif v == 'auto':
                    plots[pi][sn] = None
                    _ir.visible = False
                else:
                    plots[pi][sn] = list(fb)
                    _ir.visible = True

            ui.select(['global', 'auto', 'custom'], value=mode,
                      on_change=lambda e: on_mode(e.value)
                      ).props('dense outlined').style('font-size:11px;min-width:80px;')
            with inputs_row:
                inputs_row.visible = mode == 'custom'
                lo_val = cur[0] if isinstance(cur, list) else None
                hi_val = cur[1] if isinstance(cur, list) else None

                def on_lo(e, ti=tab_idx, pi=plot_idx, sn=setting_name):
                    plots = ctx.draft_config['tabs'][ti]['plots']
                    if sn in plots[pi] and isinstance(plots[pi][sn], list):
                        plots[pi][sn][0] = e.value

                def on_hi(e, ti=tab_idx, pi=plot_idx, sn=setting_name):
                    plots = ctx.draft_config['tabs'][ti]['plots']
                    if sn in plots[pi] and isinstance(plots[pi][sn], list):
                        plots[pi][sn][1] = e.value

                ui.number(value=lo_val, format='%.4g', on_change=on_lo,
                          label='min').classes('w-24').props('dense clearable')
                ui.number(value=hi_val, format='%.4g', on_change=on_hi,
                          label='max').classes('w-24').props('dense clearable')
    ctx._plot_lim_row = _plot_lim_row

    @ui.refreshable
    def _cfg_global_lims():
        cfg = ctx.draft_config
        if cfg is None:
            return
        with ui.card().classes('w-full').style(_CFG_CARD):
            ui.label('Global Axis Limits').style(
                'font-size:14px;font-weight:700;margin-bottom:6px;')
            ui.label(
                'Applied to all plots of that type unless overridden per-plot.'
            ).style('font-size:11px;color:var(--cc-text-muted);margin-bottom:10px;')
            for key, (title, _) in PLOT_REGISTRY.items():
                with ui.expansion(title).classes('w-full').style('margin-top:4px;'):
                    extra = [('ylim2', 'Y2')] if key == 'cavity_freq' else []
                    for sn, lbl in [('xlim', 'X'), ('ylim', 'Y')] + extra:
                        _global_lim_row(key, sn, lbl)
    ctx.cfg_global_lims = _cfg_global_lims

    @ui.refreshable
    def _cfg_style():
        cfg = ctx.draft_config
        if cfg is None:
            return
        cur_theme = cfg.get('theme', 'custom')
        cur_fs = cfg.get('font_size', 'medium')
        _btn = 'font-size:11px;padding:4px 10px;border-radius:4px;'
        _active = 'background:#FF780A;color:#fff;'
        _inactive = 'background:var(--cc-bg-card);color:var(--cc-text-btn);'
        with ui.card().classes('w-full').style(_CFG_CARD):
            ui.label('Style').style('font-size:14px;font-weight:700;margin-bottom:8px;')
            ui.label('Theme').style(
                'font-size:12px;color:var(--cc-text-muted);margin-bottom:4px;')
            with ui.row().classes('items-center gap-2').style(
                    'flex-wrap:wrap;margin-bottom:12px;'):
                for t in THEMES:
                    is_active = t == cur_theme
                    def _on_theme(_, theme=t):
                        ctx.draft_config['theme'] = theme
                        _cfg_style.refresh()
                    ui.button(t, on_click=_on_theme).style(
                        _btn + (_active if is_active else _inactive)
                    ).props('no-caps dense flat')
            ui.label('Font size').style(
                'font-size:12px;color:var(--cc-text-muted);margin-bottom:4px;')
            with ui.row().classes('items-center gap-2').style(
                    'flex-wrap:wrap;margin-bottom:12px;'):
                for name in FONT_SIZE_PRESETS:
                    is_active = name == cur_fs
                    def _on_fs(_, n=name):
                        ctx.draft_config['font_size'] = n
                        _cfg_style.refresh()
                    ui.button(name, on_click=_on_fs).style(
                        _btn + (_active if is_active else _inactive)
                    ).props('no-caps dense flat')
    ctx.cfg_style = _cfg_style

    @ui.refreshable
    def _cfg_label_tables():
        cfg = ctx.draft_config
        if cfg is None:
            return
        with ui.card().classes('w-full').style(_CFG_CARD):
            with ui.row().classes('items-center justify-between w-full').style(
                    'margin-bottom:8px;'):
                ui.label('Label Tables').style('font-size:14px;font-weight:700;')
                ui.button('+ Add table',
                          on_click=ctx._add_label_table).props('flat dense size=sm')
            all_tables = cfg.get('label_tables', [])
            active_name = cfg.get('active_label_table', '')
            table_names = [t.get('name', '') for t in all_tables]
            def on_active_change(e):
                ctx.draft_config['active_label_table'] = e.value
            ui.select(
                options=table_names if table_names else [''],
                value=active_name if active_name in table_names else (
                    table_names[0] if table_names else ''),
                label='Active table',
                on_change=on_active_change,
            ).classes('w-64').props('dense outlined')
            seq_windows = ctx.state.seq_window_entries()
            for lti, ltable in enumerate(all_tables):
                lt_name = ltable.get('name', '')
                exp = ui.expansion(lt_name, value=(lti in ctx.lt_open)).classes(
                    'w-full').style('margin-top:6px;')
                exp.on('update:modelValue', lambda e, idx=lti: (
                    ctx.lt_open.add(idx) if e.args else ctx.lt_open.discard(idx)))
                with exp:
                    with ui.row().classes('items-center gap-2').style('margin-bottom:8px;'):
                        ltn_in = ui.input('Table name', value=lt_name).classes(
                            'flex-1').props('dense outlined')
                        ltn_in.on('blur', lambda e, idx=lti: ctx._set_table_name(
                            idx, e.sender.value))
                        if len(all_tables) > 1:
                            ui.button('Remove',
                                      on_click=lambda _, idx=lti: ctx._remove_label_table(idx)
                                      ).props('flat dense size=sm color=negative')
                    labels_list = ltable.get('labels', [])
                    if not seq_windows:
                        ui.label(
                            'No sequence received yet — run an experiment shot to '
                            'populate window list.'
                        ).style('font-size:11px;color:var(--cc-text-faint);font-style:italic;')
                    else:
                        with ui.row().classes('items-center gap-2').style(
                                'padding:2px 0;border-bottom:1px solid '
                                'var(--cc-border-menu);margin-bottom:4px;'):
                            for hdr, w in [('Win', '28px'), ('Type', '44px'),
                                           ('Sequence entry', '160px'), ('Label', '')]:
                                ui.label(hdr).style(
                                    'font-size:11px;color:var(--cc-text-muted);'
                                    + ('min-width:{};'.format(w) if w else ''))
                        fixed_overrides_list = ltable.get('fixed_overrides', [])
                        for win in seq_windows:
                            ti = win['trace_idx']
                            cur_label = labels_list[ti] if ti < len(labels_list) else ''
                            if (ti < len(fixed_overrides_list)
                                    and fixed_overrides_list[ti] is not None):
                                eff_fixed = fixed_overrides_list[ti]
                            else:
                                eff_fixed = win['is_fixed']
                            eff_type = 'fixed' if eff_fixed else 'sweep'
                            with ui.row().classes('items-center gap-2').style(
                                    'margin-top:3px;'):
                                ui.label(str(ti)).style(
                                    'font-size:12px;color:var(--cc-text-dim);min-width:28px;')
                                ui.select(
                                    options=['sweep', 'fixed'],
                                    value=eff_type,
                                    on_change=lambda e, t_idx=lti, w_idx=ti:
                                        ctx._set_window_fixed(t_idx, w_idx, e.value == 'fixed'),
                                ).classes('w-20').props('dense outlined')
                                ui.label(win['seq_entry']).style(
                                    'font-size:11px;color:var(--cc-text-muted);'
                                    'min-width:160px;font-family:monospace;')
                                lbl_in = ui.input(
                                    value=cur_label, placeholder='(no label)'
                                ).classes('w-28').props('dense outlined')
                                def _on_lbl(e, t_idx=lti, w_idx=ti):
                                    ctx._set_window_label(t_idx, w_idx, e.sender.value)
                                lbl_in.on('blur', _on_lbl)
    ctx.cfg_label_tables = _cfg_label_tables

    @ui.refreshable
    def _cfg_tabs():
        cfg = ctx.draft_config
        if cfg is None:
            return
        active_lt = next((t for t in cfg.get('label_tables', [])
                          if t.get('name') == cfg.get('active_label_table', '')), {})
        all_draft_labels = [lb for lb in active_lt.get('labels', []) if lb]
        for ti, tab in enumerate(cfg.get('tabs', [])):
            with ui.card().classes('w-full').style(_CFG_CARD):
                with ui.row().classes('items-center gap-2 w-full').style(
                        'margin-bottom:8px;'):
                    ui.label('Tab name:').style('color:var(--cc-text-dim);font-size:12px;')
                    ni = ui.input(value=tab['name']).classes('flex-1')
                    ni.on('blur', lambda e, idx=ti: ctx._set_tab_name(idx, e.sender.value))
                    if len(cfg['tabs']) > 1:
                        ui.button('Remove tab',
                                  on_click=lambda _, idx=ti: ctx._remove_tab(idx)
                                  ).props('flat dense color=negative size=sm')
                raw_plots = tab.get('plots', [])
                plots = [_normalize_plot_item(p) for p in raw_plots]
                plots = [p for p in plots if p is not None]
                for pi, plot_item in enumerate(plots):
                    key = plot_item.get('key', '')
                    wf = plot_item.get('window_filter')
                    with ui.element('div').style('margin-bottom:8px;'):
                        with ui.row().classes('items-center gap-1'):
                            ui.label('{}.'.format(pi + 1)).style(
                                'color:var(--cc-text-dim);font-size:12px;min-width:18px;')
                            ui.select(
                                options={k: v[0] for k, v in PLOT_REGISTRY.items()},
                                value=key,
                                on_change=lambda e, t=ti, p=pi: ctx._set_plot(t, p, e.value),
                            ).classes('flex-1')
                            ui.button('↑', on_click=lambda _, t=ti, p=pi: ctx._move_plot(
                                t, p, -1)).props('dense flat').set_enabled(pi > 0)
                            ui.button('↓', on_click=lambda _, t=ti, p=pi: ctx._move_plot(
                                t, p, 1)).props('dense flat').set_enabled(
                                    pi < len(plots) - 1)
                            ui.button('✕', on_click=lambda _, t=ti, p=pi: ctx._remove_plot(
                                t, p)).props('dense flat color=negative')
                        if all_draft_labels and key in (
                                'cavity_trace', 'cavity_freq', 'cavity_phase', 'cavity_amp'):
                            with ui.row().classes('items-center gap-1').style(
                                    'padding-left:22px;margin-top:2px;flex-wrap:wrap;'):
                                ui.label('Windows:').style(
                                    'font-size:11px;color:var(--cc-text-muted);min-width:60px;')
                                def on_all_wf(e, t=ti, p=pi):
                                    item = ctx.draft_config['tabs'][t]['plots'][p]
                                    if not isinstance(item, dict):
                                        return
                                    if e.value:
                                        item.pop('window_filter', None)
                                    else:
                                        item['window_filter'] = []
                                    ctx.cfg_tabs.refresh()
                                ui.checkbox('all', value=(wf is None),
                                            on_change=on_all_wf).props('dense')
                                if wf is not None:
                                    for lbl in all_draft_labels:
                                        def on_lbl_wf(e, t=ti, p=pi, lb=lbl):
                                            item = ctx.draft_config['tabs'][t]['plots'][p]
                                            if not isinstance(item, dict):
                                                return
                                            cur = list(item.get('window_filter') or [])
                                            if e.value:
                                                if lb not in cur:
                                                    cur.append(lb)
                                            else:
                                                if lb in cur:
                                                    cur.remove(lb)
                                            item['window_filter'] = cur
                                        ui.checkbox(lbl, value=(lbl in wf),
                                                    on_change=on_lbl_wf).props('dense')
                        extra = [('ylim2', 'Y2')] if key == 'cavity_freq' else []
                        for sn, lbl in [('xlim', 'X'), ('ylim', 'Y')] + extra:
                            _plot_lim_row(ti, pi, sn, lbl)
                if len(plots) < 9:
                    ui.button('+ Add plot',
                              on_click=lambda _, idx=ti: ctx._add_plot(idx)
                              ).props('flat dense size=sm')
        ui.button('+ Add tab', on_click=ctx._add_tab).props('flat dense')
    ctx.cfg_tabs = _cfg_tabs


def _setup_draft_mutators(ctx):
    def _set_tab_name(tab_idx, name):
        ctx.draft_config['tabs'][tab_idx]['name'] = name
    ctx._set_tab_name = _set_tab_name

    def _set_plot(tab_idx, plot_idx, key):
        plots = ctx.draft_config['tabs'][tab_idx]['plots']
        item = _normalize_plot_item(plots[plot_idx]) or {'key': key}
        item['key'] = key
        item.pop('window_filter', None)
        plots[plot_idx] = item
        ctx.cfg_tabs.refresh()
    ctx._set_plot = _set_plot

    def _move_plot(tab_idx, plot_idx, direction):
        plots = ctx.draft_config['tabs'][tab_idx]['plots']
        new_idx = plot_idx + direction
        if 0 <= new_idx < len(plots):
            plots[plot_idx], plots[new_idx] = plots[new_idx], plots[plot_idx]
        ctx.cfg_tabs.refresh()
    ctx._move_plot = _move_plot

    def _remove_plot(tab_idx, plot_idx):
        ctx.draft_config['tabs'][tab_idx]['plots'].pop(plot_idx)
        ctx.cfg_tabs.refresh()
    ctx._remove_plot = _remove_plot

    def _add_plot(tab_idx):
        all_keys = list(PLOT_REGISTRY.keys())
        existing_keys = {
            (_normalize_plot_item(p) or {}).get('key')
            for p in ctx.draft_config['tabs'][tab_idx]['plots']
        }
        new_key = next((k for k in all_keys if k not in existing_keys), all_keys[0])
        ctx.draft_config['tabs'][tab_idx]['plots'].append({'key': new_key})
        ctx.cfg_tabs.refresh()
    ctx._add_plot = _add_plot

    def _remove_tab(tab_idx):
        ctx.draft_config['tabs'].pop(tab_idx)
        ctx.cfg_tabs.refresh()
    ctx._remove_tab = _remove_tab

    def _add_tab():
        ctx.draft_config['tabs'].append({'name': 'New Tab', 'plots': []})
        ctx.cfg_tabs.refresh()
    ctx._add_tab = _add_tab

    def _add_label_table():
        tables = ctx.draft_config.setdefault('label_tables', [])
        n = len(tables)
        tables.append({'name': 'Table {}'.format(n + 1), 'sweep': {}, 'fixed': {}})
        ctx.cfg_label_tables.refresh()
        ctx.cfg_tabs.refresh()
    ctx._add_label_table = _add_label_table

    def _remove_label_table(idx):
        tables = ctx.draft_config.get('label_tables', [])
        if 0 <= idx < len(tables):
            tables.pop(idx)
        ctx.cfg_label_tables.refresh()
        ctx.cfg_tabs.refresh()
    ctx._remove_label_table = _remove_label_table

    def _set_table_name(idx, name):
        tables = ctx.draft_config.get('label_tables', [])
        if 0 <= idx < len(tables):
            old = tables[idx].get('name', '')
            tables[idx]['name'] = name
            if ctx.draft_config.get('active_label_table') == old:
                ctx.draft_config['active_label_table'] = name
        ctx.cfg_label_tables.refresh()
        ctx.cfg_tabs.refresh()
    ctx._set_table_name = _set_table_name

    def _set_window_label(table_idx, window_idx, label):
        tables = ctx.draft_config.get('label_tables', [])
        if 0 <= table_idx < len(tables):
            labels = tables[table_idx].setdefault('labels', [])
            while len(labels) <= window_idx:
                labels.append('')
            labels[window_idx] = label
    ctx._set_window_label = _set_window_label

    def _set_window_fixed(table_idx, window_idx, is_fixed):
        tables = ctx.draft_config.get('label_tables', [])
        if 0 <= table_idx < len(tables):
            overrides = tables[table_idx].setdefault('fixed_overrides', [])
            while len(overrides) <= window_idx:
                overrides.append(None)
            overrides[window_idx] = is_fixed
    ctx._set_window_fixed = _set_window_fixed


def _build_plot_area(ctx):
    with ui.element('div').classes('plot-wrapper') as ctx.plot_wrapper_el:
        with ui.element('div').classes('plot-panel') as ctx.plot_panel_el:
            ctx.plot_ref['el'] = ui.plotly(ctx.state.make_figure())
            ctx.plot_ref['el'].style('width: 100%; height: 850px;')

        with ui.element('div').classes('custom-legend-panel') as ctx.legend_panel_el:
            @ui.refreshable
            def legend_panel_content():
                try:
                    fig = ctx.state.make_figure_for_tab(ctx.local_active_tab)
                except Exception:
                    return
                groups = {}
                for trace in fig.data:
                    if getattr(trace, 'showlegend', None) is False:
                        continue
                    name = getattr(trace, 'name', '') or ''
                    if not name:
                        continue
                    lg = getattr(trace, 'legend', 'legend') or 'legend'
                    color = None
                    if hasattr(trace, 'marker') and trace.marker:
                        c = getattr(trace.marker, 'color', None)
                        if isinstance(c, str) and c:
                            color = c
                    if not color and hasattr(trace, 'line') and trace.line:
                        c = getattr(trace.line, 'color', None)
                        if isinstance(c, str) and c:
                            color = c
                    groups.setdefault(lg, []).append((name, color or '#888888'))
                if not groups:
                    ui.label('No traces').style(
                        'font-size:10px;color:var(--cc-text-faint);')
                    return
                first = True
                for lg_key in sorted(groups.keys()):
                    if not first:
                        ui.element('div').classes('custom-legend-sep')
                    first = False
                    for name, color in groups[lg_key]:
                        with ui.element('div').classes('custom-legend-item'):
                            ui.element('div').classes('custom-legend-swatch').style(
                                'background:{};'.format(color))
                            ui.label(name).classes('custom-legend-label')
            ctx.legend_panel_content = legend_panel_content
            legend_panel_content()
        ctx.legend_panel_el.visible = False

        def _toggle_legend_panel():
            ctx.show_legend_panel = not ctx.show_legend_panel
            ctx.legend_panel_el.visible = ctx.show_legend_panel

        def _toggle_subplot_legend():
            show = not ctx.state.layout_config.get('show_legend', True)
            ctx.state.update_layout_field('show_legend', show)
            if ctx.subplot_legend_label:
                ctx.subplot_legend_label.text = 'Sub: On' if show else 'Sub: Off'

        def _cycle_legend_pos():
            cur = ctx.state.layout_config.get('legend_position', 'inner_top_left')
            idx = _POSITIONS.index(cur) if cur in _POSITIONS else 0
            nxt = _POSITIONS[(idx + 1) % len(_POSITIONS)]
            ctx.state.update_layout_field('legend_position', nxt)
            if ctx.legend_pos_label:
                ctx.legend_pos_label.text = _POS_LABELS[nxt]

        with ui.element('div').classes('plot-controls'):
            with ui.element('button').classes('custom-legend-toggle').on(
                    'click', lambda _: _toggle_legend_panel()):
                ui.label('≡ Legend')
            with ui.element('button').classes('custom-legend-toggle').on(
                    'click', lambda _: _toggle_subplot_legend()):
                show0 = ctx.state.layout_config.get('show_legend', True)
                ctx.subplot_legend_label = ui.label('Sub: On' if show0 else 'Sub: Off')
            with ui.element('button').classes('custom-legend-toggle').on(
                    'click', lambda _: _cycle_legend_pos()):
                pos0 = ctx.state.layout_config.get('legend_position', 'inner_top_left')
                ctx.legend_pos_label = ui.label(_POS_LABELS.get(pos0, 'TL'))

    with ui.element('div').classes('configure-panel') as ctx.configure_panel_el:
        ctx.configure_panel_el.visible = False
        with ui.row().classes('items-center justify-between w-full').style(
                'margin-bottom:12px;'):
            ui.label('Configure').style('font-size:16px;font-weight:700;')
            with ui.row().classes('gap-2'):
                ui.button('Save', on_click=lambda: ctx._save_configure()).props(
                    'color=primary dense')
                ui.button('Cancel', on_click=lambda: ctx._close_configure()).props(
                    'flat dense')

    with ui.element('div').classes('configure-panel') as ctx.fit_panel_el:
        ctx.fit_panel_el.visible = False
        with ui.row().classes('items-center justify-between w-full').style(
                'margin-bottom:12px;'):
            ui.label('Fit').style('font-size:16px;font-weight:700;')
            with ui.row().classes('gap-2 items-center'):
                ctx.fit_fn_select = ui.select(
                    options=ctx.state.fit_labels,
                    value=ctx.state.fit_labels[ctx.state.fit_index],
                    label='Default function',
                    on_change=lambda e: ctx.state.set_fit(e.value),
                ).style('min-width:170px;')
                ui.button('Clear all', on_click=lambda: (
                    ctx.state.clear_all_fits(),
                    ctx.fit_targets_content.refresh(),
                )).props('flat dense color=negative')
                ui.button('Close', on_click=lambda: ctx._close_fit_panel()).props(
                    'flat dense')

        @ui.refreshable
        def fit_targets_content():
            targets = ctx.state.get_fit_targets()
            if not targets:
                ui.label('No data available to fit.').style(
                    'color:var(--cc-text-muted);font-size:13px;')
                return
            grouped: dict = {}
            for tgt in targets:
                grouped.setdefault(tgt['plot_key'], []).append(tgt)
            for pk, group_title in _FIT_GROUP_ORDER:
                if pk not in grouped:
                    continue
                with ui.element('div').classes('fit-group'):
                    ui.label(group_title).classes('fit-group-header')
                    for tgt in grouped[pk]:
                        ti, lbl = tgt['trace_idx'], tgt['label']
                        has_fit = (pk, ti) in ctx.state.fit_overlays
                        fn_key = (pk, ti)
                        cur_fn = ctx.trace_fit_fns.get(
                            fn_key, ctx.state.fit_labels[ctx.state.fit_index])
                        with ui.element('div').classes('fit-row'):
                            ui.label('●' if has_fit else '○').classes(
                                'fit-dot-active' if has_fit else 'fit-dot-inactive')
                            ui.label(lbl).classes('fit-trace-label')
                            ui.select(
                                options=ctx.state.fit_labels,
                                value=cur_fn,
                                on_change=lambda e, k=fn_key: ctx.trace_fit_fns.update(
                                    {k: e.value}),
                            ).style('min-width:148px;').props('dense outlined')
                            ui.button('Fit', on_click=lambda _pk=pk, _ti=ti, _k=fn_key: (
                                ctx.state.do_fit(_pk, _ti, ctx.trace_fit_fns.get(
                                    _k, ctx.state.fit_labels[ctx.state.fit_index])),
                                ctx.fit_targets_content.refresh(),
                            )).props('color=primary dense size=sm')
                            ui.button('✕', on_click=lambda _pk=pk, _ti=ti: (
                                ctx.state.clear_fit(_pk, _ti),
                                ctx.fit_targets_content.refresh(),
                            )).props('flat dense size=sm color=negative')
                        if has_fit:
                            overlay = ctx.state.fit_overlays.get((pk, ti))
                            result = overlay.get('title', '') if overlay else ''
                            ui.label(result).style(
                                'font-size:12px;color:var(--cc-text);'
                                'font-family:monospace;font-weight:600;'
                                'padding:2px 0 4px 26px;')
        ctx.fit_targets_content = fit_targets_content
        fit_targets_content()


def _build_right_column(ctx):
    with ui.element('div').classes('fit-panel'):
        ui.label('Fit').style('font-weight:700;font-size:15px;margin-bottom:8px;')
        ctx.fit_select = ui.select(
            options=ctx.state.fit_labels,
            value=ctx.state.fit_labels[ctx.state.fit_index],
            label='Function',
            on_change=lambda e: ctx.state.set_fit(e.value),
        ).style('width:100%;margin-bottom:6px;')

        @ui.refreshable
        def _quick_target_select():
            targets = ctx.state.get_fit_targets()
            if not targets:
                ui.label('No data').style('font-size:11px;color:var(--cc-text-muted);')
                ctx.quick_target = None
                return
            if ctx.quick_target is None:
                ctx.quick_target = targets[0]
            opts = {'{} / {}'.format(t['plot_key'].replace('_', ' '), t['label']): t
                    for t in targets}
            cur_key = '{} / {}'.format(
                (ctx.quick_target or targets[0])['plot_key'].replace('_', ' '),
                (ctx.quick_target or targets[0])['label'])
            if cur_key not in opts:
                cur_key = next(iter(opts))
            def _on_target_change(e):
                ctx.quick_target = opts.get(e.value)
            ui.select(
                options=list(opts.keys()),
                value=cur_key,
                label='Trace',
                on_change=_on_target_change,
            ).style('width:100%;margin-bottom:6px;')
        ctx.quick_target_select = _quick_target_select
        _quick_target_select()

        def _do_quick_fit():
            tgt = ctx.quick_target
            if tgt is None:
                return
            ctx.state.do_fit(tgt['plot_key'], tgt['trace_idx'],
                             ctx.state.fit_labels[ctx.state.fit_index])
            overlay = ctx.state.fit_overlays.get((tgt['plot_key'], tgt['trace_idx']))
            if ctx.quick_result_label:
                ctx.quick_result_label.text = (
                    overlay.get('title', 'done') if overlay else 'failed')

        with ui.row().classes('gap-1 items-center').style('margin-bottom:6px;'):
            ui.button('Fit', on_click=lambda: _do_quick_fit()).props(
                'color=primary dense').style('flex:1;')
            ui.button('⊞', on_click=lambda: ctx._open_fit_panel()).props(
                'flat dense').style('font-size:15px;padding:2px 6px;min-width:unset;')
            ui.button('✕', on_click=lambda: ctx.state.clear_all_fits()).props(
                'flat dense color=negative').style('min-width:unset;')

        ctx.quick_result_label = ui.label('').style(
            'font-size:11px;color:var(--cc-text-dim);font-family:monospace;'
            'word-break:break-all;margin-bottom:4px;min-height:14px;')

        def _toggle_hide_fit():
            cur = ctx.state.layout_config.get('show_fit', True)
            new_val = not cur
            ctx.state.update_layout_field('show_fit', new_val)
            if ctx.hide_fit_label:
                ctx.hide_fit_label.text = 'Hide fit' if new_val else 'Show fit'

        with ui.element('button').classes('custom-legend-toggle').on(
                'click', lambda _: _toggle_hide_fit()):
            ctx.hide_fit_label = ui.label(
                'Hide fit' if ctx.state.layout_config.get('show_fit', True)
                else 'Show fit')

    with ui.element('div').classes('status-panel'):
        ui.label('Status').style('font-weight: 700; font-size: 16px;')
        for key in [
            'Experiment', 'Clock', 'Cavity', 'Shots',
            'X axis', 'Fit', 'Updated',
            'Clock file', 'Cavity file', 'Error',
        ]:
            with ui.element('div').classes('kv-row'):
                ui.label(key).classes('kv-key')
                ctx.status_rows[key] = ui.label('').classes('kv-val')

    with ui.element('div').classes('seq-panel'):
        ui.label('Sequence').style('font-weight:700;font-size:15px;margin-bottom:6px;')

        @ui.refreshable
        def sequence_content():
            rows, sweep = ctx.state.sequence_display()
            if sweep and any(v is not None for v in sweep):
                low, high, fixed = sweep
                parts = []
                if low is not None and high is not None:
                    parts.append('Sweep: {:.4g} → {:.4g}'.format(low, high))
                if fixed is not None:
                    parts.append('Fixed: {:.4g}'.format(fixed))
                ui.label('  |  '.join(parts)).classes('seq-sweep-info')
            if not rows:
                ui.label('No sequence').style(
                    'color:var(--cc-text-muted);font-size:12px;')
                return
            with ui.element('div').classes('seq-row seq-hdr'):
                ui.label('#').classes('seq-col-idx')
                ui.label('T').style('font-size:10px;')
                ui.label('Sequence').classes('seq-col-entry')
                ui.label('Label').classes('seq-col-label')
            for row in rows:
                with ui.element('div').classes('seq-row'):
                    idx_str = (str(row['trace_idx'])
                               if row['trace_idx'] is not None else '')
                    ui.label(idx_str).classes('seq-col-idx')
                    badge_cls = 'seq-badge seq-badge-{}'.format(row['kind'])
                    badge_text = {'sweep': 'S', 'fixed': 'F', 'other': '·'}[row['kind']]
                    ui.label(badge_text).classes(badge_cls)
                    ui.label(row['text']).classes('seq-col-entry')
                    ui.label(row['label']).classes('seq-col-label')
        ctx.sequence_content = sequence_content
        sequence_content()

    with ui.element('div').classes('error-log-panel'):
        with ui.row().classes('items-center justify-between w-full').style(
                'margin-bottom:8px;'):
            ui.label('Error Log').style('font-weight:700;font-size:15px;')
            ui.button('Clear', on_click=ctx.state.clear_errors).props('flat dense size=sm')

        @ui.refreshable
        def error_log_content():
            snap = ctx.state.snapshot()
            entries = snap.get('error_log', [])
            if not entries:
                ui.label('No errors').style(
                    'color:var(--cc-text-muted);font-size:12px;')
                return
            for idx, entry in enumerate(entries):
                elem_id = 'err-{}'.format(idx)
                with ui.element('div').classes('error-entry').props(
                        'id="{}"'.format(elem_id)):
                    ui.label(entry['ts']).classes('error-ts')
                    ui.label(entry['short']).classes('error-msg')
                    with ui.expansion('traceback').props('dense').style(
                            'font-size:10px;color:var(--cc-text-muted);'):
                        ui.label(entry['tb']).style(
                            'white-space:pre-wrap;word-break:break-all;'
                            'font-size:10px;font-family:monospace;')
        ctx.error_log_content = error_log_content
        error_log_content()


def _setup_tab_handlers(ctx):
    def _rebuild_tab_bar():
        ctx.tab_bar_el.clear()
        ctx.tab_buttons.clear()
        snap = ctx.state.snapshot()
        with ctx.tab_bar_el:
            for i, name in enumerate(snap['tab_names']):
                is_active = (i == ctx.local_active_tab
                             and not ctx.configure_active
                             and not ctx.fit_panel_active)
                btn = ui.element('button').classes(
                    'tab-btn tab-btn-active' if is_active else 'tab-btn')
                btn.on('click', lambda _, idx=i: ctx._select_tab(idx))
                with btn:
                    ui.label(name)
                ctx.tab_buttons.append(btn)
            fit_cls = 'tab-btn tab-btn-active' if ctx.fit_panel_active else 'tab-btn'
            fit_btn = ui.element('button').classes(fit_cls)
            fit_btn.on('click', lambda _: ctx._toggle_fit_panel())
            with fit_btn:
                ui.label('⊞ Fit')
            ctx.fit_panel_btn = fit_btn
            cfg_cls = 'tab-btn tab-btn-active' if ctx.configure_active else 'tab-btn'
            cfg_btn = ui.element('button').classes(cfg_cls)
            cfg_btn.on('click', lambda _: ctx._toggle_configure())
            with cfg_btn:
                ui.label('⚙ Configure')
            ctx.configure_btn = cfg_btn
    ctx._rebuild_tab_bar = _rebuild_tab_bar

    def _toggle_configure():
        if ctx.configure_active:
            ctx._close_configure()
        else:
            ctx._open_configure()
    ctx._toggle_configure = _toggle_configure

    def _toggle_fit_panel():
        if ctx.fit_panel_active:
            ctx._close_fit_panel()
        else:
            ctx._open_fit_panel()
    ctx._toggle_fit_panel = _toggle_fit_panel

    _rebuild_tab_bar()


def _setup_panel_handlers(ctx):
    def _select_tab(idx):
        ctx.local_active_tab = idx
        if ctx.configure_active:
            ctx.configure_panel_el.visible = False
            ctx.configure_active = False
        if ctx.fit_panel_active:
            ctx.fit_panel_active = False
            ctx.fit_panel_el.visible = False
            ctx.plot_wrapper_el.visible = True
        for i, btn in enumerate(ctx.tab_buttons):
            btn.classes(replace='tab-btn tab-btn-active' if i == idx else 'tab-btn')
        if ctx.fit_panel_btn:
            ctx.fit_panel_btn.classes(replace='tab-btn')
        if ctx.configure_btn:
            ctx.configure_btn.classes(replace='tab-btn')
        asyncio.ensure_future(_select_tab_async(idx))
    ctx._select_tab = _select_tab

    async def _select_tab_async(idx):
        # Read version BEFORE building so any shot arriving during build
        # causes the timer to detect a mismatch and trigger a follow-up update.
        pre_version = ctx.state.version
        fig = await asyncio.to_thread(ctx.state.make_figure_for_tab, idx)
        # Force Plotly.newPlot (clear+recreate) so subplot-structure changes render correctly.
        ctx.plot_panel_el.clear()
        with ctx.plot_panel_el:
            ctx.plot_ref['el'] = ui.plotly(fig)
            ctx.plot_ref['el'].style('width: 100%; height: {}px;'.format(
                fig.layout.height or 840))
        ctx.legend_panel_content.refresh()
        ctx.last_seen['version'] = pre_version

    def _open_configure():
        if ctx.fit_panel_active:
            ctx.fit_panel_active = False
            ctx.fit_panel_el.visible = False
        ctx.configure_active = True
        ctx.draft_config = copy.deepcopy(ctx.state.layout_config)
        ctx.lt_open.clear()
        ctx.cfg_global_lims.refresh()
        ctx.cfg_style.refresh()
        ctx.cfg_label_tables.refresh()
        ctx.cfg_tabs.refresh()
        ctx._select_cfg_tab('layout')
        ctx.configure_panel_el.visible = True
        ctx.fit_panel_el.visible = False
        ctx.plot_wrapper_el.visible = False
        for btn in ctx.tab_buttons:
            btn.classes(replace='tab-btn')
        if ctx.fit_panel_btn:
            ctx.fit_panel_btn.classes(replace='tab-btn')
        if ctx.configure_btn:
            ctx.configure_btn.classes(replace='tab-btn tab-btn-active')
    ctx._open_configure = _open_configure

    def _close_configure():
        ctx.configure_active = False
        ctx.configure_panel_el.visible = False
        ctx.plot_wrapper_el.visible = True
        active = ctx.local_active_tab
        for i, btn in enumerate(ctx.tab_buttons):
            btn.classes(replace='tab-btn tab-btn-active' if i == active else 'tab-btn')
        if ctx.fit_panel_btn:
            ctx.fit_panel_btn.classes(replace='tab-btn')
        if ctx.configure_btn:
            ctx.configure_btn.classes(replace='tab-btn')
    ctx._close_configure = _close_configure

    def _open_fit_panel():
        if ctx.configure_active:
            ctx.configure_panel_el.visible = False
            ctx.configure_active = False
        ctx.fit_panel_active = True
        ctx.fit_targets_content.refresh()
        ctx.fit_panel_el.visible = True
        ctx.plot_wrapper_el.visible = False
        for btn in ctx.tab_buttons:
            btn.classes(replace='tab-btn')
        if ctx.configure_btn:
            ctx.configure_btn.classes(replace='tab-btn')
        if ctx.fit_panel_btn:
            ctx.fit_panel_btn.classes(replace='tab-btn tab-btn-active')
    ctx._open_fit_panel = _open_fit_panel

    def _close_fit_panel():
        ctx.fit_panel_active = False
        ctx.fit_panel_el.visible = False
        ctx.plot_wrapper_el.visible = True
        active = ctx.local_active_tab
        for i, btn in enumerate(ctx.tab_buttons):
            btn.classes(replace='tab-btn tab-btn-active' if i == active else 'tab-btn')
        if ctx.fit_panel_btn:
            ctx.fit_panel_btn.classes(replace='tab-btn')
        if ctx.configure_btn:
            ctx.configure_btn.classes(replace='tab-btn')
    ctx._close_fit_panel = _close_fit_panel

    def _save_configure():
        ctx.state.save_layout(copy.deepcopy(ctx.draft_config))
        ui.run_javascript(_page_theme_js(ctx.draft_config.get('theme', 'custom')))
        _close_configure()
        ctx._rebuild_tab_bar()
    ctx._save_configure = _save_configure


def _init_configure_content(ctx):
    with ctx.configure_panel_el:
        ctx.cfg_tab_bar_el = ui.element('div').classes('cfg-tab-bar')
        with ui.element('div') as _cfg_sec_layout:
            ctx.cfg_global_lims()
            ctx.cfg_tabs()
        with ui.element('div') as _cfg_sec_labels:
            ctx.cfg_label_tables()
        with ui.element('div') as _cfg_sec_style:
            ctx.cfg_style()
        ctx.cfg_section_els['layout'] = _cfg_sec_layout
        ctx.cfg_section_els['labels'] = _cfg_sec_labels
        ctx.cfg_section_els['style'] = _cfg_sec_style
        ctx._build_cfg_tab_bar()
        ctx._select_cfg_tab('layout')


def _setup_timer(ctx):
    def _upd(el, text):
        if el.text != text:
            el.text = text

    async def refresh():
        snap = ctx.state.snapshot()
        connected = snap['connected']
        _upd(ctx.status_label, '{} | clock {} | cavity {}'.format(
            snap['message'],
            'on' if connected.get('clock_pico') else 'off',
            'on' if connected.get('cavity_probe_pico') else 'off',
        ))
        _upd(ctx.status_rows['Experiment'], snap['expt'])
        _upd(ctx.status_rows['Clock'],
             'connected' if connected.get('clock_pico') else 'offline')
        _upd(ctx.status_rows['Cavity'],
             'connected' if connected.get('cavity_probe_pico') else 'offline')
        _upd(ctx.status_rows['Shots'],
             '{}/{}'.format(snap['shot_counter'], snap['counter_thresh']))
        _upd(ctx.status_rows['X axis'],
             snap['x_param'] if snap['x_label'] == 'specify param' else snap['x_label'])
        _upd(ctx.status_rows['Fit'], snap['fit_label'])
        _upd(ctx.status_rows['Updated'],
             time.strftime('%H:%M:%S', time.localtime(snap['last_update']))
             if snap['last_update'] else '')
        _upd(ctx.status_rows['Clock file'], snap['last_clock_path'])
        _upd(ctx.status_rows['Cavity file'], snap['last_cavity_path'])
        _upd(ctx.status_rows['Error'],
             snap['last_error'].splitlines()[-1] if snap['last_error'] else '')

        if ctx.x_select.value != snap['x_label']:
            ctx.x_select.value = snap['x_label']
        if ctx.fit_select.value != snap['fit_label']:
            ctx.fit_select.value = snap['fit_label']
        if ctx.fit_fn_select.value != snap['fit_label']:
            ctx.fit_fn_select.value = snap['fit_label']
        if snap['x_param'] and ctx.param_input.value != snap['x_param']:
            ctx.param_input.value = snap['x_param']

        if snap['tab_names'] != ctx.last_seen['tab_names']:
            ctx.last_seen['tab_names'] = snap['tab_names']
            ctx._rebuild_tab_bar()
        elif not ctx.configure_active and not ctx.fit_panel_active:
            active = ctx.local_active_tab
            for i, btn in enumerate(ctx.tab_buttons):
                btn.classes(replace='tab-btn tab-btn-active' if i == active else 'tab-btn')

        if snap['version'] != ctx.last_seen['version']:
            ctx.last_seen['version'] = snap['version']
            cur_keys = [(t['plot_key'], t['trace_idx']) for t in ctx.state.get_fit_targets()]
            if cur_keys != ctx.last_seen['fit_target_keys']:
                ctx.last_seen['fit_target_keys'] = cur_keys
                ctx.quick_target_select.refresh()
            if not ctx.configure_active and not ctx.fit_panel_active:
                active = ctx.local_active_tab
                fig = await asyncio.to_thread(ctx.state.make_figure_for_tab, active)
                ctx.plot_ref['el'].update_figure(fig)
                ctx.plot_ref['el'].style('width: 100%; height: {}px;'.format(
                    fig.layout.height or 840))
                ctx.legend_panel_content.refresh()
                # Pre-build all other tabs in the background so switching is instant.
                for i in range(len(snap['tab_names'])):
                    if i != active:
                        asyncio.ensure_future(
                            asyncio.to_thread(ctx.state.make_figure_for_tab, i))

        if snap['error_log_version'] != ctx.last_seen['error_log_version']:
            ctx.last_seen['error_log_version'] = snap['error_log_version']
            ctx.error_log_content.refresh()

        if snap['seq_version'] != ctx.last_seen['seq_version']:
            ctx.last_seen['seq_version'] = snap['seq_version']
            ctx.sequence_content.refresh()

    ui.timer(.5, refresh)
    ui.timer(0, refresh, once=True)


def build_page():
    ctx = _PageContext(state)
    _add_page_css()
    _build_topbar(ctx)
    ctx.tab_bar_el = ui.element('div').classes('tab-bar')
    _setup_configure_helpers(ctx)
    _setup_draft_mutators(ctx)
    with ui.element('div').classes('main-grid'):
        with ui.element('div'):
            _build_plot_area(ctx)
        with ui.element('div').classes('right-col'):
            _build_right_column(ctx)
    _setup_tab_handlers(ctx)
    _setup_panel_handlers(ctx)
    _init_configure_content(ctx)
    _setup_timer(ctx)
    ui.run_javascript(_page_theme_js(ctx.state.layout_config.get('theme', 'custom')))
