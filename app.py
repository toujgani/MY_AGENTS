"""Dashboard web Streamlit pour la plateforme Multi-Agent AI Browser Automation."""

from datetime import datetime
import json
import pandas as pd
import streamlit as st

from agents.agents import (
    check_ollama_status,
    pull_ollama_model,
    run_mission_pipeline,
)
from automation.batch_importer import build_batch_payloads, load_tabular_file
from automation.daily_report import build_daily_summary, export_daily_report, format_daily_markdown
from automation.document_reader import (
    compare_document_with_page,
    inspect_image_with_ollama,
    read_pdf_text,
)
from automation.notifier import (
    load_notifications_config,
    save_notifications_config,
    send_alert,
)
from automation.rules_engine import (
    compute_page_hash,
    delete_rule,
    evaluate_rules,
    load_rules,
    upsert_rule,
)
from browser.actions_registry import (
    build_action_from_recording,
    build_action_from_scan,
    delete_action,
    find_action,
    get_actions_for_url,
    load_actions,
    save_actions,
    upsert_action,
)
from browser.controller import BrowserController
from config import (
    DEFAULT_PARALLEL_EXECUTION,
    DEMO_SITE_PATH,
    MODEL,
    PERFORMANCE_PROFILES,
    RECOMMENDED_MODELS,
)
from database import (
    create_pending_action,
    delete_scheduled_job,
    get_notifications,
    get_pending_actions,
    get_scheduled_jobs,
    get_tasks,
    initialize_database,
    save_scheduled_job,
    save_task,
    toggle_scheduled_job,
    update_pending_action_status,
)
from scheduler.runner import MissionScheduler, run_single_scheduled_job

st.set_page_config(
    page_title="Multi-Agent AI Automation",
    page_icon="🤖",
    layout="wide",
)

initialize_database()


@st.cache_resource
def get_scheduler() -> MissionScheduler:
    """Initialise un unique planificateur en arrière-plan pour l'application."""
    sched = MissionScheduler()
    sched.start()
    return sched


scheduler = get_scheduler()

defaults = {
    "browser": None,
    "page_data": None,
    "last_result": None,
    "scanned_dom": None,
    "is_recording": False,
    "recorded_events": [],
    "continuous_running": False,
    "continuous_cycles": 0,
    "continuous_last_hash": "",
    "continuous_logs": [],
    "continuous_interval": 30,
    "continuous_only_on_change": True,
    "continuous_prompt": "Analyse la page, détecte les dossiers complets et exécute les mises à jour autorisées.",
    "site_url_input": DEMO_SITE_PATH.resolve().as_uri(),
}
for k, v in defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v


def _execute_or_queue_proposals(
    proposals: list[dict],
    page_url: str,
    mission_id: str,
    auto_pilot_enabled: bool,
    page_chars: int,
) -> tuple[list[str], int]:
    auto_done: list[str] = []
    queued = 0
    browser = st.session_state.browser
    connected = browser is not None and browser.is_connected()

    for proposal in proposals:
        aname = proposal["action_name"]
        adef = find_action(aname)
        requires_confirm = bool(adef.get("requires_confirmation", True)) if adef else True

        if auto_pilot_enabled and adef and not requires_confirm and connected:
            try:
                exec_res = browser.execute_controlled_action(adef, proposal["payload"])
                create_pending_action(
                    action_name=aname,
                    target_url=page_url,
                    payload=proposal["payload"],
                    reason=proposal.get("reason", ""),
                    mission_id=mission_id,
                    status="executed",
                    execution_result=exec_res["feedback"],
                )
                auto_done.append(f"{aname} -> {exec_res['feedback']}")
                st.session_state.page_data = browser.read_page(max_chars=page_chars)
            except Exception as exc:
                create_pending_action(
                    action_name=aname,
                    target_url=page_url,
                    payload=proposal["payload"],
                    reason=proposal.get("reason", ""),
                    mission_id=mission_id,
                    status="failed",
                    execution_result=str(exc),
                )
                send_alert(f"Échec action {aname}", str(exc), level="warning")
        else:
            create_pending_action(
                action_name=aname,
                target_url=page_url,
                payload=proposal["payload"],
                reason=proposal.get("reason", ""),
                mission_id=mission_id,
                status="pending",
            )
            queued += 1
    return auto_done, queued


st.title("Multi-Agent AI Browser Automation")
st.caption("100 % local | Pilote continu | Auto-scan & Macro Recorder | Excel/CSV | PDF | Règles & Alertes")

# --- Sidebar ---
st.sidebar.header("1. Moteur IA & Vitesse")
ollama_status = check_ollama_status()
installed_models = ollama_status.get("models", [])
available_choices = list(dict.fromkeys(installed_models + RECOMMENDED_MODELS))
default_idx = available_choices.index(MODEL) if MODEL in available_choices else 0

selected_model = st.sidebar.selectbox(
    "Modèle Ollama",
    available_choices,
    index=default_idx,
    help="qwen2.5:1.5b = très rapide (GPU 2 Go) | qwen2.5:3b = équilibré | qwen2.5:7b = complexe.",
)
model_is_installed = any(
    m == selected_model or m.startswith(f"{selected_model}:")
    for m in installed_models
)

if not ollama_status["online"]:
    st.sidebar.error("Ollama hors ligne. Lance `ollama serve`.")
elif model_is_installed:
    st.sidebar.success(f"Ollama prêt · `{selected_model}`")
else:
    st.sidebar.warning(f"Modèle `{selected_model}` non installé.")
    if st.sidebar.button(f"Télécharger `{selected_model}`"):
        with st.spinner(f"Téléchargement de `{selected_model}`..."):
            try:
                pull_ollama_model(selected_model)
                st.sidebar.success(f"`{selected_model}` téléchargé !")
                st.rerun()
            except Exception as exc:
                st.sidebar.error(f"Échec : {exc}")

profile_name = st.sidebar.selectbox(
    "Profil d'exécution",
    list(PERFORMANCE_PROFILES.keys()),
    index=1,
)
profile_cfg = PERFORMANCE_PROFILES[profile_name]

auto_pilot = st.sidebar.checkbox(
    "Exécution automatique (actions sans confirmation)",
    value=True,
)
parallel_mode = st.sidebar.checkbox(
    "Mode parallèle (Validator + Operator)",
    value=DEFAULT_PARALLEL_EXECUTION,
    disabled=(profile_cfg["mode"] != "full"),
)

st.sidebar.divider()
st.sidebar.header("2. Navigateur Playwright")
if st.sidebar.button("Charger le portail de démo"):
    st.session_state.site_url_input = DEMO_SITE_PATH.resolve().as_uri()

site_url = st.sidebar.text_input("Adresse du site professionnel", key="site_url_input")
col_open, col_close = st.sidebar.columns(2)
with col_open:
    if st.button("Ouvrir", use_container_width=True):
        try:
            if st.session_state.browser:
                st.session_state.browser.close()
            browser = BrowserController(headless=False)
            title = browser.open(site_url)
            st.session_state.browser = browser
            st.session_state.page_data = browser.read_page(max_chars=profile_cfg["page_chars"])
            st.session_state.scanned_dom = None
            st.sidebar.success(f"Ouvert : {title}")
        except Exception as exc:
            st.sidebar.error(str(exc))

with col_close:
    if st.button("Fermer", use_container_width=True):
        st.session_state.continuous_running = False
        if st.session_state.browser:
            st.session_state.browser.close()
            st.session_state.browser = None
        st.sidebar.info("Navigateur fermé.")

if st.sidebar.button("Lire la page actuelle", use_container_width=True):
    try:
        browser = st.session_state.browser
        if browser is None or not browser.is_connected():
            st.sidebar.error("Ouvre d'abord le navigateur.")
        else:
            st.session_state.page_data = browser.read_page(max_chars=profile_cfg["page_chars"])
            st.sidebar.success("Contenu actualisé.")
    except Exception as exc:
        st.sidebar.error(str(exc))

browser_connected = (
    st.session_state.browser is not None and st.session_state.browser.is_connected()
)
st.sidebar.caption("État navigateur : " + ("Connecté" if browser_connected else "Déconnecté"))

# --- Métriques équipe ---
st.subheader("Équipe d'agents IA")
c1, c2, c3, c4 = st.columns(4)
pending_count = len(get_pending_actions(status_filter="pending"))
with c1:
    st.metric("Researcher", "Prêt", "Lecture & Extraction")
with c2:
    st.metric("Validator", "Prêt", "Contrôle & PDF")
with c3:
    st.metric("Operator", "Auto" if auto_pilot else "Manuel", f"{pending_count} en attente")
with c4:
    loop_label = "ACTIF" if st.session_state.continuous_running else profile_cfg["mode"].upper()
    st.metric("Pilote", loop_label, f"{st.session_state.continuous_cycles} cycle(s)")

st.divider()

(
    tab_mission,
    tab_actions,
    tab_batch,
    tab_docs,
    tab_rules,
    tab_schedule,
    tab_history,
) = st.tabs(
    [
        "Mission & Pilote Continu",
        f"Personnaliser & Actions ({pending_count})",
        "Import Excel / Batch",
        "Documents & PDF",
        "Règles & Alertes",
        "Planificateur & Bilan",
        "Historique",
    ]
)

# === ONGLET 1 : MISSION & PILOTE CONTINU ===
with tab_mission:
    page_data = st.session_state.page_data
    if page_data:
        rule_hits = evaluate_rules(page_data["content"])
        if rule_hits:
            for hit in rule_hits:
                msg = f"**Règle instantanée ({hit['label']})** : {hit['message']} — `{', '.join(hit['matches'])}`"
                if hit["severity"] == "critical":
                    st.error(msg)
                else:
                    st.warning(msg)

        matching_actions = get_actions_for_url(page_data["url"])
        with st.expander(
            f"Page active : {page_data['title']} ({page_data['url']}) · {len(matching_actions)} action(s)",
            expanded=False,
        ):
            st.text(page_data["content"][:3000])
    else:
        st.info("Clique sur **Ouvrir** dans la barre latérale pour démarrer.")

    # --- Pilote Continu (Démarrer / Pause) ---
    with st.container(border=True):
        st.markdown("### Mode Continu en direct (toute la journée jusqu'à Pause)")
        pc1, pc2, pc3 = st.columns([2, 1, 1])
        with pc1:
            st.session_state.continuous_prompt = st.text_input(
                "Mission automatique en boucle",
                value=st.session_state.continuous_prompt,
                disabled=st.session_state.continuous_running,
            )
        with pc2:
            st.session_state.continuous_interval = st.number_input(
                "Intervalle (secondes)",
                min_value=5,
                max_value=3600,
                value=int(st.session_state.continuous_interval),
                disabled=st.session_state.continuous_running,
            )
        with pc3:
            st.session_state.continuous_only_on_change = st.checkbox(
                "Agir seulement si la page change",
                value=st.session_state.continuous_only_on_change,
                disabled=st.session_state.continuous_running,
            )

        b_start, b_pause, _ = st.columns([1, 1, 3])
        with b_start:
            if st.button(
                "Démarrer en continu",
                type="primary",
                disabled=st.session_state.continuous_running,
            ):
                if not browser_connected:
                    st.error("Ouvre d'abord le navigateur.")
                elif not ollama_status["online"] or not model_is_installed:
                    st.error("Vérifie qu'Ollama et le modèle sont prêts.")
                else:
                    st.session_state.continuous_running = True
                    st.session_state.continuous_last_hash = ""
                    st.rerun()
        with b_pause:
            if st.button(
                "Mettre en pause",
                disabled=not st.session_state.continuous_running,
            ):
                st.session_state.continuous_running = False
                st.info("Mode continu mis en pause.")
                st.rerun()

        if st.session_state.continuous_running:
            @st.fragment(run_every=int(st.session_state.continuous_interval))
            def _continuous_worker() -> None:
                if not st.session_state.continuous_running:
                    return
                browser = st.session_state.browser
                if browser is None or not browser.is_connected():
                    st.session_state.continuous_running = False
                    st.error("Navigateur déconnecté : mode continu arrêté.")
                    return

                now_str = datetime.now().strftime("%H:%M:%S")
                try:
                    fresh_page = browser.read_page(max_chars=profile_cfg["page_chars"])
                    st.session_state.page_data = fresh_page
                    new_hash = compute_page_hash(fresh_page["content"])
                    st.session_state.continuous_cycles += 1

                    if (
                        st.session_state.continuous_only_on_change
                        and new_hash == st.session_state.continuous_last_hash
                    ):
                        st.session_state.continuous_logs.insert(
                            0, f"[{now_str}] Cycle #{st.session_state.continuous_cycles} : aucun changement détecté (IA ignorée)."
                        )
                    else:
                        st.session_state.continuous_last_hash = new_hash
                        hits = evaluate_rules(fresh_page["content"])
                        for hit in hits:
                            if hit["severity"] == "critical":
                                send_alert(hit["label"], hit["message"], level="critical")

                        allowed = get_actions_for_url(fresh_page["url"])
                        res = run_mission_pipeline(
                            task=st.session_state.continuous_prompt,
                            page_data=fresh_page,
                            allowed_actions=allowed,
                            mode=profile_cfg["mode"],
                            model=selected_model,
                            max_tokens=profile_cfg["max_tokens"],
                            page_chars=profile_cfg["page_chars"],
                        )
                        mid = res["mission_id"]
                        save_task("Researcher", st.session_state.continuous_prompt, res["research"], "Continu", mid)
                        save_task("Supervisor", st.session_state.continuous_prompt, res["report"], "Continu", mid)
                        auto_done, queued = _execute_or_queue_proposals(
                            res.get("proposed_actions", []),
                            fresh_page["url"],
                            mid,
                            auto_pilot,
                            profile_cfg["page_chars"],
                        )
                        st.session_state.continuous_last_hash = compute_page_hash(
                            st.session_state.page_data["content"]
                        )
                        st.session_state.continuous_logs.insert(
                            0,
                            f"[{now_str}] Cycle #{st.session_state.continuous_cycles} (mission {mid}) : "
                            f"{len(auto_done)} auto, {queued} en attente, {len(hits)} alerte(s).",
                        )
                except Exception as exc:
                    st.session_state.continuous_logs.insert(0, f"[{now_str}] Erreur : {exc}")

                st.session_state.continuous_logs = st.session_state.continuous_logs[:15]
                st.success(f"Pilote continu actif · Cycle #{st.session_state.continuous_cycles} ({now_str})")
                for entry in st.session_state.continuous_logs[:5]:
                    st.caption(entry)

            _continuous_worker()
        elif st.session_state.continuous_logs:
            with st.expander("Journal du pilote continu", expanded=False):
                for entry in st.session_state.continuous_logs:
                    st.caption(entry)

    st.divider()
    st.subheader("Mission manuelle")
    preset = st.selectbox(
        "Modèle de mission rapide",
        [
            "Personnalisée",
            "Analyser les dossiers et anomalies (lecture seule)",
            "Analyser et mettre à jour automatiquement le dossier prêt",
        ],
    )
    default_prompt = ""
    if preset == "Analyser les dossiers et anomalies (lecture seule)":
        default_prompt = (
            "Analyse les informations affichées. Identifie les dossiers présents, "
            "leur statut, les informations manquantes et anomalies sans modifier le site."
        )
    elif preset == "Analyser et mettre à jour automatiquement le dossier prêt":
        default_prompt = (
            "Identifie le dossier complet prêt pour vérification finale et prépare "
            "sa mise à jour au statut 'Vérifié' via l'action autorisée."
        )

    task = st.text_area("Décris la mission à confier aux agents", value=default_prompt, height=100)
    if st.button("Lancer les agents", type="primary"):
        if not task.strip():
            st.warning("Décris une mission.")
        elif page_data is None:
            st.warning("Ouvre le site et lis une page d'abord.")
        elif not ollama_status["online"] or not model_is_installed:
            st.error("Vérifie qu'Ollama et le modèle sont prêts.")
        else:
            allowed_actions = get_actions_for_url(page_data["url"])
            live_status = st.empty()
            live_boxes = {
                "Researcher": st.empty(),
                "Validator": st.empty(),
                "Operator": st.empty(),
                "Supervisor": st.empty(),
            }

            def _on_start(agent_name: str) -> None:
                live_status.info(f"En cours : **{agent_name}** (`{selected_model}`)...")

            def _on_chunk(agent_name: str, partial: str) -> None:
                if agent_name in live_boxes:
                    live_boxes[agent_name].markdown(f"**{agent_name} (en direct) :**\n\n{partial}")

            def _on_done(agent_name: str, final_text: str) -> None:
                if agent_name in live_boxes:
                    live_boxes[agent_name].markdown(f"**{agent_name} :**\n\n{final_text}")

            try:
                result = run_mission_pipeline(
                    task=task,
                    page_data=page_data,
                    allowed_actions=allowed_actions,
                    parallel=parallel_mode,
                    mode=profile_cfg["mode"],
                    model=selected_model,
                    max_tokens=profile_cfg["max_tokens"],
                    page_chars=profile_cfg["page_chars"],
                    on_agent_start=_on_start,
                    on_agent_done=_on_done,
                    on_chunk=None if (parallel_mode and profile_cfg["mode"] == "full") else _on_chunk,
                )
                live_status.empty()
                mid = result["mission_id"]
                save_task("Researcher", task, result["research"], "Terminé", mid)
                save_task("Validator", task, result["validation"], "Terminé", mid)
                save_task("Operator", task, result["operator"], "Terminé", mid)
                save_task("Supervisor", task, result["report"], "Terminé", mid)

                auto_done, queued = _execute_or_queue_proposals(
                    result.get("proposed_actions", []),
                    page_data["url"],
                    mid,
                    auto_pilot,
                    profile_cfg["page_chars"],
                )
                result["auto_executed"] = auto_done
                st.session_state.last_result = result
                for box in live_boxes.values():
                    box.empty()
                st.success(f"Mission {mid} terminée ({len(auto_done)} auto, {queued} en attente).")
            except Exception as exc:
                live_status.empty()
                st.error(f"Erreur : {exc}")

    if st.session_state.last_result:
        res = st.session_state.last_result
        for msg in res.get("auto_executed", []):
            st.success(f"Exécution automatique : {msg}")
        with st.expander("1. Recherche (Researcher)", expanded=True):
            st.write(res["research"])
        with st.expander("2. Vérification (Validator)", expanded=False):
            st.write(res["validation"])
        with st.expander("3. Actions proposées (Operator)", expanded=False):
            st.write(res["operator"])
        st.subheader("4. Rapport final (Supervisor)")
        st.write(res["report"])

# === ONGLET 2 : PERSONNALISER & ACTIONS ===
with tab_actions:
    col_scan_box, col_rec_box = st.columns(2)

    with col_scan_box:
        st.subheader("1. Scanner automatique de formulaire")
        if st.button("Scanner les champs de la page ouverte"):
            if not browser_connected:
                st.error("Ouvre d'abord le navigateur.")
            else:
                try:
                    st.session_state.scanned_dom = st.session_state.browser.scan_page_forms()
                    st.success("Champs détectés !")
                except Exception as exc:
                    st.error(str(exc))

    with col_rec_box:
        st.subheader("2. Enregistreur de clics (Macro Recorder)")
        if not st.session_state.is_recording:
            if st.button("Démarrer l'enregistrement de mes gestes"):
                if not browser_connected:
                    st.error("Ouvre d'abord le navigateur.")
                else:
                    st.session_state.browser.start_recording()
                    st.session_state.is_recording = True
                    st.session_state.recorded_events = []
                    st.rerun()
        else:
            st.warning("Enregistrement actif : effectue tes saisies et clics dans Chromium puis arrête.")
            if st.button("Arrêter l'enregistrement", type="primary"):
                events = st.session_state.browser.stop_recording()
                st.session_state.is_recording = False
                st.session_state.recorded_events = events
                st.rerun()

    if st.session_state.recorded_events:
        with st.form("save_recorded_action_form"):
            st.markdown(f"**{len(st.session_state.recorded_events)} geste(s) enregistré(s)**")
            st.json(st.session_state.recorded_events)
            rec_label = st.text_input("Nom du scénario enregistré", placeholder="Ex: Saisie client automatique")
            rec_url = st.text_input(
                "Filtre URL",
                value=st.session_state.page_data["url"].split("?")[0].split("/")[-1]
                if st.session_state.page_data else "",
            )
            rec_confirm = st.checkbox("Demander confirmation avant exécution", value=False)
            if st.form_submit_button("Sauvegarder ce scénario"):
                if rec_label.strip():
                    built = build_action_from_recording(
                        name=rec_label,
                        label=rec_label,
                        url_contains=rec_url,
                        requires_confirmation=rec_confirm,
                        recorded_events=st.session_state.recorded_events,
                    )
                    upsert_action(built)
                    st.session_state.recorded_events = []
                    st.success(f"Scénario `{built['name']}` enregistré !")
                    st.rerun()

    if st.session_state.scanned_dom:
        scan = st.session_state.scanned_dom
        with st.form("auto_build_action_form"):
            st.markdown(f"**Formulaire scanné sur :** `{scan.get('url', '')}`")
            new_label = st.text_input("Nom de l'action", placeholder="Ex: Mettre à jour client")
            new_url_filter = st.text_input(
                "Filtre URL",
                value=scan.get("url", "").split("?")[0].split("/")[-1] or scan.get("url", ""),
            )
            field_options = scan.get("fields", [])
            selected_indices = st.multiselect(
                "Champs à automatiser",
                options=list(range(len(field_options))),
                format_func=lambda i: f"{field_options[i]['label']} ({field_options[i]['kind']} -> {field_options[i]['selector']})",
            )
            btn_options = [""] + [b["selector"] for b in scan.get("buttons", [])]
            btn_labels = {"": "Aucun bouton"}
            for b in scan.get("buttons", []):
                btn_labels[b["selector"]] = f"{b['label']} ({b['selector']})"
            submit_sel = st.selectbox("Bouton à cliquer", options=btn_options, format_func=lambda s: btn_labels.get(s, s))
            auto_mode_choice = st.radio(
                "Exécution",
                ["Automatique (sans confirmation)", "Contrôlée (avec confirmation)"],
                horizontal=True,
            )
            if st.form_submit_button("Enregistrer l'action scannée", type="primary"):
                if new_label.strip() and (selected_indices or submit_sel):
                    built = build_action_from_scan(
                        name=new_label,
                        label=new_label,
                        url_contains=new_url_filter,
                        requires_confirmation=auto_mode_choice.startswith("Contrôlée"),
                        selected_fields=[field_options[i] for i in selected_indices],
                        submit_selector=submit_sel,
                    )
                    upsert_action(built)
                    st.success(f"Action `{built['name']}` ajoutée !")
                    st.rerun()

    st.divider()
    st.subheader("3. Actions en attente de validation")
    pending_list = get_pending_actions(status_filter="pending")
    if not pending_list:
        st.info("Aucune action en attente.")
    else:
        for item in pending_list:
            action_id = item["id"]
            action_def = find_action(item["action_name"])
            label = action_def.get("label", item["action_name"]) if action_def else item["action_name"]
            with st.container(border=True):
                st.markdown(f"**#{action_id} — {label}** (`{item['action_name']}`)")
                edited_payload = {
                    k: st.text_input(f"`{k}`", value=str(v), key=f"pending_{action_id}_{k}")
                    for k, v in item["payload"].items()
                }
                b1, b2, _ = st.columns([1, 1, 3])
                with b1:
                    if st.button("Approuver et exécuter", key=f"approve_{action_id}", type="primary"):
                        if action_def and browser_connected:
                            try:
                                exec_res = st.session_state.browser.execute_controlled_action(action_def, edited_payload)
                                update_pending_action_status(action_id, "executed", exec_res["feedback"])
                                st.session_state.page_data = st.session_state.browser.read_page(profile_cfg["page_chars"])
                                st.success(exec_res["feedback"])
                                st.rerun()
                            except Exception as exc:
                                update_pending_action_status(action_id, "failed", str(exc))
                                st.error(str(exc))
                        else:
                            st.error("Navigateur fermé ou action introuvable.")
                with b2:
                    if st.button("Rejeter", key=f"reject_{action_id}"):
                        update_pending_action_status(action_id, "rejected", "Rejetée")
                        st.rerun()

    st.divider()
    st.subheader("4. Actions configurées")
    all_actions = load_actions()
    for act in all_actions:
        is_confirm = bool(act.get("requires_confirmation", True))
        with st.container(border=True):
            ac1, ac2, ac3 = st.columns([3, 1, 1])
            with ac1:
                st.markdown(f"**{act.get('label', act['name'])}** (`{act['name']}`) · *{'Manuel' if is_confirm else 'Auto'}*")
                st.caption(f"URL : `{act.get('url_contains', '*')}` | {len(act.get('steps', []))} étape(s)")
            with ac2:
                if st.button("Passer Auto" if is_confirm else "Passer Manuel", key=f"toggle_act_{act['name']}"):
                    act["requires_confirmation"] = not is_confirm
                    upsert_action(act)
                    st.rerun()
            with ac3:
                if st.button("Supprimer", key=f"del_act_{act['name']}"):
                    delete_action(act["name"])
                    st.rerun()

    with st.expander("Éditeur JSON avancé (data/actions_config.json)"):
        raw_cfg = json.dumps({"actions": all_actions}, ensure_ascii=False, indent=2)
        edited_cfg = st.text_area("JSON des actions", value=raw_cfg, height=220)
        if st.button("Sauvegarder JSON actions"):
            try:
                parsed = json.loads(edited_cfg)
                save_actions(parsed["actions"])
                st.success("Sauvegardé.")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

# === ONGLET 3 : IMPORT EXCEL / CSV & BOUCLE TABLEAU ===
with tab_batch:
    st.subheader("1. Saisie automatique depuis un fichier Excel / CSV")
    uploaded_table = st.file_uploader("Choisis un fichier .xlsx ou .csv", type=["csv", "xlsx", "xls"])
    all_actions_batch = load_actions()

    if uploaded_table and all_actions_batch:
        rows = load_tabular_file(uploaded_table, uploaded_table.name)
        st.write(f"**{len(rows)} ligne(s) chargée(s)**")
        if rows:
            st.dataframe(pd.DataFrame(rows[:10]), use_container_width=True)
            cols = ["(Ignorer)"] + list(rows[0].keys())
            target_act_name = st.selectbox(
                "Action à exécuter pour chaque ligne",
                [a["name"] for a in all_actions_batch],
                key="excel_action_select",
            )
            target_act = find_action(target_act_name)
            if target_act:
                col_map = {}
                for param in target_act.get("parameters", []):
                    pname = param["name"]
                    col_map[pname] = st.selectbox(
                        f"Colonne pour `{pname}`",
                        cols,
                        key=f"map_excel_{pname}",
                    )
                if st.button("Exécuter tout le lot dans le navigateur", type="primary"):
                    if not browser_connected:
                        st.error("Ouvre d'abord le navigateur sur la page cible.")
                    else:
                        valid_items, invalid_items = build_batch_payloads(rows, target_act, col_map)
                        if invalid_items:
                            st.warning(f"{len(invalid_items)} ligne(s) invalide(s) ignorée(s) : {invalid_items[:3]}")
                        if valid_items:
                            batch_res = st.session_state.browser.execute_batch_actions(
                                target_act, [item["payload"] for item in valid_items]
                            )
                            ok_cnt = sum(1 for r in batch_res if r["success"])
                            st.success(f"Lot terminé : {ok_cnt}/{len(batch_res)} ligne(s) réussie(s).")
                            st.json(batch_res)

    st.divider()
    st.subheader("2. Boucle automatique sur le tableau HTML de la page")
    table_sel = st.text_input("Sélecteur CSS du tableau", value="table")
    if st.button("Extraire les lignes du tableau de la page"):
        if not browser_connected:
            st.error("Ouvre d'abord le navigateur.")
        else:
            try:
                table_rows = st.session_state.browser.extract_table_rows(table_sel)
                st.session_state.extracted_table_rows = table_rows
                st.success(f"{len(table_rows)} ligne(s) extraite(s).")
            except Exception as exc:
                st.error(str(exc))

    if st.session_state.get("extracted_table_rows"):
        trows = st.session_state.extracted_table_rows
        st.dataframe(pd.DataFrame(trows), use_container_width=True)
        if all_actions_batch and trows:
            t_act_name = st.selectbox(
                "Action en boucle sur ce tableau",
                [a["name"] for a in all_actions_batch],
                key="table_loop_action",
            )
            t_act = find_action(t_act_name)
            if t_act:
                t_cols = ["(Ignorer)"] + list(trows[0].keys())
                t_map = {
                    p["name"]: st.selectbox(f"Colonne tableau -> `{p['name']}`", t_cols, key=f"map_tbl_{p['name']}")
                    for p in t_act.get("parameters", [])
                }
                if st.button("Traiter toutes les lignes du tableau"):
                    if not browser_connected:
                        st.error("Navigateur déconnecté.")
                    else:
                        valid_t, invalid_t = build_batch_payloads(trows, t_act, t_map)
                        if valid_t:
                            res_t = st.session_state.browser.execute_batch_actions(
                                t_act, [i["payload"] for i in valid_t]
                            )
                            st.success(f"Boucle terminée : {sum(1 for x in res_t if x['success'])}/{len(res_t)} réussie(s).")
                            st.json(res_t)
                        if invalid_t:
                            st.warning(f"{len(invalid_t)} ligne(s) ignorée(s).")

# === ONGLET 4 : DOCUMENTS & PDF ===
with tab_docs:
    st.subheader("Contrôle de pièces jointes (PDF / Images) face à la page web")
    doc_col1, doc_col2 = st.columns(2)
    extracted_doc_text = st.session_state.get("doc_extracted_text", "")

    with doc_col1:
        pdf_file = st.file_uploader("Téléverser un PDF (facture, RIB, dossier)", type=["pdf"])
        if pdf_file and st.button("Extraire le texte du PDF"):
            pdf_info = read_pdf_text(pdf_file)
            st.session_state.doc_extracted_text = pdf_info["text"]
            extracted_doc_text = pdf_info["text"]
            st.success(f"PDF lu ({pdf_info['page_count']} page(s)).")

        dl_selector = st.text_input("Ou télécharger depuis un lien de la page (sélecteur CSS)", placeholder="a.pdf-link")
        if st.button("Télécharger et lire le PDF depuis la page"):
            if not browser_connected or not dl_selector.strip():
                st.error("Ouvre le navigateur et indique le sélecteur CSS du lien.")
            else:
                try:
                    dl_path = st.session_state.browser.download_file_from_link(dl_selector.strip())
                    pdf_info = read_pdf_text(dl_path)
                    st.session_state.doc_extracted_text = pdf_info["text"]
                    extracted_doc_text = pdf_info["text"]
                    st.success(f"Fichier `{dl_path.name}` téléchargé et lu.")
                except Exception as exc:
                    st.error(str(exc))

    with doc_col2:
        img_file = st.file_uploader("Ou analyser une image (modèle vision Ollama)", type=["png", "jpg", "jpeg"])
        vision_model = st.text_input("Modèle vision Ollama", value="qwen2.5vl:3b")
        if img_file and st.button("Lire l'image avec Ollama Vision"):
            try:
                vis_text = inspect_image_with_ollama(img_file.getvalue(), model=vision_model)
                st.session_state.doc_extracted_text = vis_text
                extracted_doc_text = vis_text
                st.success("Image analysée.")
            except Exception as exc:
                st.error(f"Erreur vision (vérifie `ollama pull {vision_model}`) : {exc}")

    if extracted_doc_text:
        st.text_area("Contenu extrait du document", value=extracted_doc_text, height=180)
        if st.button("Comparer le document avec la page active (Validator)", type="primary"):
            if not st.session_state.page_data:
                st.warning("Lis d'abord une page dans le navigateur.")
            else:
                with st.spinner("Comparaison en cours..."):
                    cmp_report = compare_document_with_page(
                        extracted_doc_text,
                        st.session_state.page_data,
                        model=selected_model,
                    )
                st.markdown("### Résultat de la comparaison")
                st.write(cmp_report)

# === ONGLET 5 : RÈGLES MÉTIER & ALERTES ===
with tab_rules:
    r_col, n_col = st.columns(2)
    with r_col:
        st.subheader("Règles métier instantanées (Python)")
        for rule in load_rules():
            with st.container(border=True):
                rc1, rc2 = st.columns([4, 1])
                with rc1:
                    st.markdown(f"**{rule['label']}** (`{rule['rule_type']}` : `{rule['pattern']}`) · *{rule['severity']}*")
                    st.caption(rule.get("message", ""))
                with rc2:
                    if st.button("Supprimer", key=f"del_rule_{rule['name']}"):
                        delete_rule(rule["name"])
                        st.rerun()

        with st.form("add_rule_form"):
            st.markdown("**Ajouter une règle instantanée**")
            r_label = st.text_input("Nom", placeholder="Ex: Urgent détecté")
            r_type = st.selectbox("Type", ["contains", "regex", "missing"])
            r_pattern = st.text_input("Mot-clé ou Regex", placeholder="Urgent")
            r_sev = st.selectbox("Gravité", ["warning", "critical", "info"])
            r_msg = st.text_input("Message d'alerte", placeholder="Dossier urgent détecté sur la page.")
            if st.form_submit_button("Ajouter la règle"):
                if r_label.strip() and r_pattern.strip():
                    upsert_rule(
                        {
                            "name": r_label.strip().lower().replace(" ", "_"),
                            "label": r_label.strip(),
                            "rule_type": r_type,
                            "pattern": r_pattern.strip(),
                            "severity": r_sev,
                            "enabled": True,
                            "message": r_msg.strip(),
                        }
                    )
                    st.rerun()

    with n_col:
        st.subheader("Canaux de notifications")
        ncfg = load_notifications_config()
        with st.form("notif_cfg_form"):
            win_toast = st.checkbox("Notification Windows (Toast)", value=bool(ncfg.get("windows_toast", False)))
            wh_on = st.checkbox("Webhook (Slack / Discord / n8n)", value=bool(ncfg.get("webhook_enabled", False)))
            wh_url = st.text_input("URL Webhook", value=ncfg.get("webhook_url", ""))
            tg_on = st.checkbox("Telegram Bot", value=bool(ncfg.get("telegram_enabled", False)))
            tg_tok = st.text_input("Telegram Bot Token", value=ncfg.get("telegram_bot_token", ""), type="password")
            tg_chat = st.text_input("Telegram Chat ID", value=ncfg.get("telegram_chat_id", ""))
            em_on = st.checkbox("E-mail SMTP (mot de passe dans env MULTIAGENT_SMTP_PASSWORD)", value=bool(ncfg.get("email_enabled", False)))
            em_host = st.text_input("Serveur SMTP", value=ncfg.get("smtp_host", ""))
            em_user = st.text_input("Expéditeur SMTP", value=ncfg.get("smtp_user", ""))
            em_to = st.text_input("Destinataire", value=ncfg.get("email_to", ""))
            if st.form_submit_button("Sauvegarder les notifications"):
                save_notifications_config(
                    {
                        "windows_toast": win_toast,
                        "webhook_enabled": wh_on,
                        "webhook_url": wh_url.strip(),
                        "telegram_enabled": tg_on,
                        "telegram_bot_token": tg_tok.strip(),
                        "telegram_chat_id": tg_chat.strip(),
                        "email_enabled": em_on,
                        "smtp_host": em_host.strip(),
                        "smtp_port": 587,
                        "smtp_user": em_user.strip(),
                        "smtp_password_env": "MULTIAGENT_SMTP_PASSWORD",
                        "email_to": em_to.strip(),
                    }
                )
                st.success("Configuration enregistrée.")

        if st.button("Tester l'envoi d'une alerte"):
            res_alert = send_alert("Test Multi-Agent AI", "Alerte de test depuis le dashboard.", level="info")
            st.info(f"Envoyée via : {', '.join(res_alert['delivered'])}")
            if res_alert["errors"]:
                st.warning("Erreurs : " + " | ".join(res_alert["errors"]))

        st.markdown("**Dernières alertes**")
        for n in get_notifications(limit=15):
            st.caption(f"[{n['level'].upper()}] **{n['title']}** : {n['message']} ({n['created_at']})")

# === ONGLET 6 : PLANIFICATEUR & BILAN JOURNALIER ===
with tab_schedule:
    st.subheader("1. Bilan de fin de journée")
    if st.button("Générer le bilan du jour maintenant", type="primary"):
        summary = build_daily_summary()
        report_file = export_daily_report(summary)
        md_text = format_daily_markdown(summary)
        st.success(f"Bilan sauvegardé dans `{report_file}`")
        st.markdown(md_text)
        st.download_button(
            "Télécharger le bilan (.md)",
            data=md_text.encode("utf-8"),
            file_name=report_file.name,
            mime="text/markdown",
        )

    st.divider()
    st.subheader("2. Programmer des tâches ou un bilan automatique à 18h00")
    with st.form("new_schedule_form"):
        job_type = st.selectbox("Type de planification", ["mission", "daily_report"])
        job_name = st.text_input("Nom de la tâche", placeholder="Audit automatique / Bilan 18h")
        job_url = st.text_input("URL du site (pour mission)", value=st.session_state.site_url_input)
        job_prompt = st.text_area(
            "Instructions (pour mission)",
            value="Analyse la page, détecte les dossiers complets et exécute les actions autorisées.",
        )
        sc1, sc2, sc3, sc4 = st.columns(4)
        with sc1:
            job_interval = st.number_input("Intervalle (minutes)", min_value=1, max_value=10080, value=15)
        with sc2:
            daily_hour = st.text_input("Heure bilan quotidien (HH:MM)", value="18:00")
        with sc3:
            job_mode = st.selectbox("Mode IA", ["smart", "fast", "full"])
        with sc4:
            job_auto = st.checkbox("Exécution auto", value=True)

        if st.form_submit_button("Ajouter la tâche programmée"):
            if job_name.strip():
                save_scheduled_job(
                    job_name.strip(),
                    job_url.strip(),
                    job_prompt.strip(),
                    int(job_interval),
                    enabled=True,
                    auto_execute=job_auto,
                    mode=job_mode,
                    job_type=job_type,
                    daily_time=daily_hour.strip() if job_type == "daily_report" else "",
                )
                scheduler.sync_jobs()
                st.success("Tâche ajoutée.")
                st.rerun()

    for job in get_scheduled_jobs():
        with st.container(border=True):
            kind_lbl = f"Bilan quotidien ({job.get('daily_time')})" if job.get("job_type") == "daily_report" else f"Toutes les {job['interval_minutes']} min"
            st.markdown(f"**#{job['id']} — {job['name']}** · {kind_lbl} · {'Active' if job['enabled'] else 'En pause'}")
            st.caption(f"Dernier statut : {job['last_status']} ({job['last_run_at'] or 'Jamais'})")
            jc1, jc2, jc3, _ = st.columns([1, 1, 1, 2])
            with jc1:
                if st.button("Exécuter maintenant", key=f"run_job_{job['id']}"):
                    outcome = run_single_scheduled_job(job, headless=True, model=selected_model)
                    st.info(outcome["message"])
                    st.rerun()
            with jc2:
                next_state = not bool(job["enabled"])
                if st.button("Activer" if next_state else "Mettre en pause", key=f"toggle_job_{job['id']}"):
                    toggle_scheduled_job(job["id"], next_state)
                    scheduler.sync_jobs()
                    st.rerun()
            with jc3:
                if st.button("Supprimer", key=f"del_job_{job['id']}"):
                    delete_scheduled_job(job["id"])
                    scheduler.sync_jobs()
                    st.rerun()

# === ONGLET 7 : HISTORIQUE ===
with tab_history:
    st.subheader("Historique des missions (SQLite)")
    f_col1, f_col2 = st.columns([1, 2])
    with f_col1:
        agent_filter = st.selectbox("Filtrer par agent", ["Tous", "Researcher", "Validator", "Operator", "Supervisor"])
    with f_col2:
        search_text = st.text_input("Rechercher dans l'historique", "")

    history = get_tasks(limit=200, agent_filter=agent_filter)
    if search_text.strip():
        needle = search_text.strip().lower()
        history = [r for r in history if needle in r[2].lower() or needle in r[3].lower()]

    if history:
        df = pd.DataFrame(history, columns=["ID", "Agent", "Mission", "Résultat", "Statut", "Date"])
        st.download_button(
            "Exporter (CSV)",
            data=df.to_csv(index=False).encode("utf-8-sig"),
            file_name="historique_missions.csv",
            mime="text/csv",
        )
        for item in history:
            with st.expander(f"Mission #{item[0]} — {item[1]} — {item[4]} ({item[5]})"):
                st.write("**Mission :**", item[2])
                st.write("**Résultat :**")
                st.write(item[3])
    else:
        st.info("Aucune mission enregistrée.")
