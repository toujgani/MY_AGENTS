# Multi-Agent AI Browser Automation (100 % Local)

Plateforme locale de pilotage multi-agents IA avec **Ollama (`qwen2.5:3b`)**, **Playwright (Chromium)**, **Streamlit** et **SQLite**.

## Architecture

- `config.py` : Configuration centrale (Ollama, modèle, base SQLite, profil navigateur).
- `database.py` : Persistance SQLite des missions, de la file de validation des actions sensibles et des tâches programmées.
- `agents/agents.py` : Quatre agents spécialisés (`Researcher`, `Validator`, `Operator`, `Supervisor`) + orchestrateur séquentiel ou parallèle.
- `browser/controller.py` : Pilotage Chromium persistant via Playwright (lecture du DOM, captures, exécution contrôlée uniquement).
- `browser/actions_registry.py` : Registre des actions autorisées définies dans `data/actions_config.json`.
- `scheduler/runner.py` : Planificateur de missions récurrentes avec `APScheduler`.
- `app.py` : Dashboard web Streamlit accessible dans Chrome (`http://localhost:8501`).
- `demo/demo_site.html` : Portail de démonstration local pour tester le workflow de A à Z.

## Lancement rapide (Windows PowerShell)

1. **Vérifier Ollama et télécharger le modèle** :
   ```powershell
   ollama pull qwen2.5:3b
   ollama serve
   ```
2. **Activer l'environnement virtuel et lancer le dashboard** :
   ```powershell
   cd c:\Bureau\cardatabase\MultiAgentAI
   .\venv\Scripts\Activate.ps1
   streamlit run app.py
   ```
3. **Ouvrir dans Chrome** : `http://localhost:8501`

## Adapter au site de votre entreprise

1. Ouvrez le site dans le navigateur piloté et connectez-vous manuellement (la session reste dans `data/browser_profile`).
2. Identifiez les sélecteurs CSS stables de vos champs avec l'inspecteur Chrome (`F12`).
3. Ajoutez vos actions autorisées dans `data/actions_config.json` (ou via l'onglet **Validation & Actions** du dashboard).
4. Toute action sensible proposée par `Operator` passe obligatoirement par votre validation manuelle avant exécution Playwright.
