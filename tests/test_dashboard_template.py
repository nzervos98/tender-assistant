from pathlib import Path


def test_profile_picker_is_visible_above_dashboard_results():
    template = Path('app/templates/dashboard.html').read_text(encoding='utf-8')
    assert 'class="dashboard-profile-picker"' in template
    assert 'onchange="this.form.requestSubmit()"' in template
    assert template.index('class="dashboard-profile-picker"') < template.index('class="dashboard-view-switch"')


def test_dashboard_gates_all_profiles_to_admin_and_keeps_actions_next_to_filters():
    template = Path('app/templates/dashboard.html').read_text(encoding='utf-8')
    main = Path('app/main.py').read_text(encoding='utf-8')
    dashboard_route = main[main.index('def dashboard('):main.index("@app.post('/ingest/run'")]

    assert 'request.state.current_user.is_admin' in template
    assert '<option value="0" {% if not profile_id %}selected{% endif %}>Όλα τα προφίλ</option>' in template
    assert 'Φίλτρα & εισαγωγή' not in template
    assert 'data-filter-widget-toggle' in template
    assert 'class="dashboard-action-menu"' in template
    assert 'Εισαγωγή ΚΗΜΔΗΣ' in template
    assert 'Ανανέωση σχετικότητας' not in template
    assert 'action="/rescore/run"' not in template
    assert 'class="drawer-section sidebar-tools"' not in template
    assert 'Ανανέωση σχετικότητας προφίλ' not in template
    assert 'Ακριβή CPV matches' in main
    assert 'Ευρύτερα / child CPV matches' in main
    assert 'Ακριβές match' in template
    assert 'Μερικό match' in template
    assert 'name="match_type" value="{{ key }}"' in template
    assert "('exact_full', 'Ακριβές'" in template
    assert "('exact_partial', 'Μερικό'" in template
    assert "('broad', 'Child / broad'" in template
    assert 'pagination.previous_url' in template
    assert 'pagination.next_url' in template
    assert 'summary.opportunities' in template


def test_dashboard_has_exact_deadline_range_and_expandable_cpv_list():
    template = Path('app/templates/dashboard.html').read_text(encoding='utf-8')

    assert 'type="text" name="deadline_from"' in template
    assert 'type="text" name="deadline_to"' in template
    assert template.count('placeholder="ηη/μμ/εεεε"') >= 2
    assert '{% for cpv in s.preview_cpvs %}' in template
    assert '+{{ s.overflow_cpvs|length }} ακόμη CPV' in template
    assert '{% for cpv in s.overflow_cpvs %}' in template
    assert 's.tender.cpv_codes[:5]' not in template


def test_dashboard_manual_ingest_is_profile_specific():
    template = Path('app/templates/dashboard.html').read_text(encoding='utf-8')

    assert 'Εισαγωγή ΚΗΜΔΗΣ για αυτό το προφίλ' in template
    assert 'Αναζητά στο ΚΗΜΔΗΣ για το διάστημα αυτό και ενημερώνει υπάρχοντες ΑΔΑΜ.' in template
    assert '<input type="hidden" name="profile_id" value="{{ profile_id or 0 }}">' in template
    assert 'Η αυτόματη ημερήσια εισαγωγή συνεχίζει να ενημερώνει όλα τα ενεργά προφίλ.' not in template


def test_rescoring_is_automatic_for_user_flows_and_admin_tool_remains():
    main = Path('app/main.py').read_text(encoding='utf-8')
    queue = Path('app/services/job_queue.py').read_text(encoding='utf-8')
    scheduler = Path('app/jobs/scheduler.py').read_text(encoding='utf-8')
    admin = Path('app/templates/admin.html').read_text(encoding='utf-8')
    signals = Path('app/templates/signals.html').read_text(encoding='utf-8')

    assert "job_type='rescore'" in main
    assert "job_type='rescore'" in queue
    assert 'every %s minutes' in scheduler
    assert 'action="/rescore/run"' in admin
    assert 'action="/rescore/run"' not in signals


def test_dashboard_sidebar_is_compact_and_notes_are_not_buried_in_more_details():
    template = Path('app/templates/dashboard.html').read_text(encoding='utf-8')

    sidebar = template.split('<aside class="side-drawer"', 1)[1].split('</aside>', 1)[0]
    more_panel = template.split('<details class="sidebar-filter-more"', 1)[1].split('</details>', 1)[0]
    assert '<h3>Σύνοψη</h3>' not in sidebar
    assert 'class="sidebar-filter-more"' in sidebar
    assert 'class="drawer-section sidebar-tools"' not in sidebar
    assert 'class="dashboard-action-menu"' in template
    assert 'dashboard-filter-widget' in template
    assert '>Σύνοψη</label>' not in template
    assert '<div class="result-note">' in template
    assert "'Επεξεργασία σημείωσης' if s.user_notes else 'Προσθήκη σημείωσης'" in template
    assert 'name="user_notes"' not in more_panel


def test_dashboard_exposes_latest_new_before_more_filters_and_multi_nuts_pickers():
    template = Path('app/templates/dashboard.html').read_text(encoding='utf-8')

    latest_position = template.index('name="new_from_last_ingest"')
    more_position = template.index('<details class="sidebar-filter-more"')
    aside_position = template.index('</aside>')
    assert latest_position > aside_position
    assert more_position < aside_position
    assert "nuts_multi_picker('region', 'dashboard-region', 'Περιοχή NUTS'" in template
    assert "name='authority_region'" not in template
    assert template.count('type="checkbox" name="new_from_last_ingest"') == 1


def test_dashboard_filter_panel_contains_search_match_filters_and_selectable_map():
    template = Path('app/templates/dashboard.html').read_text(encoding='utf-8')
    geojson = Path('app/static/nuts_level2_greece.geojson').read_text(encoding='utf-8')
    base = Path('app/templates/base.html').read_text(encoding='utf-8')
    main = Path('app/main.py').read_text(encoding='utf-8')

    assert 'dashboard-filter-form' in template
    assert 'name="q"' in template
    assert 'data-map-toggle' in template
    assert 'data-nuts-map' in template
    assert 'data-nuts-code' in template
    assert 'data-nuts-map data-geojson-url="/static/nuts_level2_greece.geojson">' in template
    assert 'data-deadline-calendar' in template
    assert 'data-calendar-prev' in template
    assert 'title = `${count} διαγωνισμοί λήγουν`' in template
    assert "@app.get('/api/dashboard/deadline-counts'" in main
    assert 'NUTS_ID' in geojson
    assert "app.mount('/static'" in main
    assert '.dashboard-shell { display:block; }' in base
    assert '.dashboard-shell > .side-drawer { position:fixed' in base
    assert 'data-filter-widget-toggle aria-controls="dashboard-filter-drawer" aria-expanded="false"' in template
    assert 'addEventListener(\'change\'' in template
    assert 'replaceWith(nextMain)' in template
    assert 'Εφαρμογή φίλτρων' not in template
    assert 'dashboard-match-filter' in template
    assert 'form="dashboard-filter-form"' in template


def test_dashboard_filter_reset_and_job_progress_follow_the_full_workflow():
    dashboard_template = Path('app/templates/dashboard.html').read_text(encoding='utf-8')
    base_template = Path('app/templates/base.html').read_text(encoding='utf-8')
    main = Path('app/main.py').read_text(encoding='utf-8')
    dashboard_route = main[main.index('def dashboard('):main.index("@app.post('/ingest/run'")]

    assert 'deadline_filter=active&user_status=all">Καθαρισμός όλων' in dashboard_template
    assert 'name="min_score"' not in dashboard_template
    assert 'min_score' not in dashboard_route
    assert "result.continuation_job?.id || result.backfill_job?.id || result.rescore_job?.id" in base_template
    assert "follow(nextStream)" in base_template
    assert 'tender-assistant-active-job:' in base_template
    assert 'data-job-restored' in base_template
    assert 'window.localStorage.setItem(storageKey' in base_template
    assert 'Η εργασία συνεχίζεται, ακόμη και μετά από αλλαγή σελίδας ή ανανέωση.' not in base_template
    assert "yield ': keep-alive\\n\\n'" in main


def test_reports_are_profile_oriented_without_all_profiles_option():
    template = Path('app/templates/reports.html').read_text(encoding='utf-8')

    assert '<option value="0"' not in template
    assert 'Οι αναφορές είναι ανά προφίλ και ακολουθούν τα ενεργά φίλτρα.' not in template
    assert "selected_profile else 'Δεν έχει επιλεγεί'" in template
    assert 'type="text" name="deadline_from"' in template
    assert 'type="text" name="deadline_to"' in template
    assert '+{{ s.overflow_cpvs|length }} ακόμη CPV' in template
    assert "nuts_multi_picker('region', 'report-region', 'Περιοχή NUTS'" in template
    assert "name='authority_region'" not in template
    assert '{% set qs = report_export_query %}' in template


def test_profile_form_hides_internal_slug_and_keeps_admin_owner_assignment():
    template = Path('app/templates/profile_form.html').read_text(encoding='utf-8')

    assert '<summary>Τεχνικά στοιχεία</summary>' not in template
    assert '<input type="hidden" name="slug" value="{{ profile.slug }}">' in template
    assert 'Ιδιοκτήτης προφίλ' in template


def test_new_profile_starts_initial_kimdis_ingest_and_detail_exposes_submission_link():
    dashboard = Path('app/templates/dashboard.html').read_text(encoding='utf-8')
    detail = Path('app/templates/tender.html').read_text(encoding='utf-8')
    main = Path('app/main.py').read_text(encoding='utf-8')

    assert "job_type='ingest'" in main
    assert "'initial_profile_ingest': True" in main
    assert 'INITIAL_PROFILE_INGEST_DAYS' in Path('app/config.py').read_text(encoding='utf-8')
    assert 'settings.initial_profile_ingest_quick_days' in dashboard
    assert 'settings.initial_profile_ingest_days' in dashboard
    assert 'tender_bidding_website(tender)' in detail
    assert 'Πλατφόρμα υποβολής' in detail
    assert 'Έλεγχος απαιτήσεων PDF' in detail


def test_latest_ingest_counter_explains_new_items_and_keeps_workflow_shortcuts():
    template = Path('app/templates/dashboard.html').read_text(encoding='utf-8')

    assert 'νέα ενεργά για το προφίλ' in template
    assert 'ενεργά πάνω από το όριο σχετικότητας' not in template
    assert 'class="workflow-quick-links"' in template
    assert '<strong>{{ summary.new_items }}</strong> νέα για το προφίλ' in template
    assert '<strong>{{ summary.saved }}</strong> αποθηκευμένα' in template
    assert '<strong>{{ summary.reviewing }}</strong> σε έλεγχο' in template
    assert '<div class="summary-strip">' not in template
    assert 'ενεργά προς έλεγχο</span>' not in template
    assert 'υψηλής προτεραιότητας</span>' not in template
    assert 'λήγουν μέσα σε 7 ημέρες</span>' not in template


def test_general_kimdis_search_only_exposes_tender_search():
    dashboard = Path('app/templates/dashboard.html').read_text(encoding='utf-8')
    detail = Path('app/templates/tender.html').read_text(encoding='utf-8')
    kimdis = Path('app/templates/kimdis_search.html').read_text(encoding='utf-8')

    assert 'context.friendly_label' not in dashboard
    assert 'ctx.friendly_label' not in detail
    assert 'Advanced αναζήτηση' not in kimdis
    assert 'Τύπος πράξης' not in kimdis
    assert 'Στάδιο αιτήματος' not in kimdis
