# Gnosis · my_ai

Gnosis est un assistant de développement local pour un utilisateur. Le backend Python utilise Ollama pour la génération, Chroma pour la recherche documentaire et FastAPI pour les échanges WebSocket. Il peut expliquer du code, lire et modifier des fichiers, mémoriser des faits de projet et demander une confirmation avant une action.

## Démarrage local

Prévoir Python 3.11, Ollama en cours d’exécution et, pour l’interface, Node.js 20 avec npm. Les commandes suivantes utilisent PowerShell depuis la racine du dépôt.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt -c constraints-tested.txt
ollama pull qwen3:4b-instruct
ollama pull nomic-embed-text
python server.py
```

Le premier modèle répond aux messages. Le second indexe les documents et les souvenirs. Chroma utilise le stockage intégré dans `data/chroma_db/`. Docker est facultatif pour le chat et nécessaire pour l’outil `run_code`.

Depuis un deuxième terminal à la racine, vérifier que les modèles et la mémoire sont prêts, puis lancer l’interface.

```powershell
Invoke-RestMethod http://127.0.0.1:8001/ready
cd web-ui
npm ci
npm run dev
```

Attendre le statut `ready` puis ouvrir [l’interface locale](http://localhost:3000). Pendant le préchauffage, la route peut renvoyer HTTP 503. Vérifier `ollama list` si ce statut persiste. Le WebSocket utilise `ws://127.0.0.1:8001/ws`. Après installation, `start.bat` lance les deux services sous Windows depuis un environnement où Python est disponible. La console seule se lance avec `python main.py`.

## Configuration et données

Les valeurs par défaut permettent un démarrage local. Pour les personnaliser, copier [.env.example](.env.example) vers `.env` si ce fichier n’existe pas. Garder les secrets hors de Git. Les variables publiques de Next.js se configurent séparément dans `web-ui/.env.local`.

| Paramètre | Usage |
| --- | --- |
| `OLLAMA_MODEL_SMART`, `OLLAMA_MODEL_FAST` | Modèles du premier tour et des continuations |
| `OLLAMA_EMBED_MODEL` | Modèle d’indexation. Tester tout changement sur une copie de la base |
| `OLLAMA_MAIN_GPU`, `OLLAMA_NUM_GPU` | GPU 0 par défaut. Utiliser `OLLAMA_NUM_GPU=0` pour le CPU |
| `RESPONSE_PROFILE` | Profil `balanced` ou `fast` |
| `AUTO_RUN_DANGEROUS_TOOLS` | Laisser à `false` pour conserver les confirmations |

Conserver l’écoute locale par défaut. Le mode réseau exige WSS, des origines HTTPS explicites et un jeton transmis par l’en-tête `X-Agent-Token`. Pour un navigateur, prévoir un proxy qui authentifie l’utilisateur. Ne jamais placer le jeton dans une URL ou une variable publique.

Arrêter le backend avant une ingestion en ligne de commande ou une restauration. Sauvegarder la base avant toute migration.

```powershell
python backup.py backup
python ingest.py data/knowledge/
```

## Vérification

Depuis la racine avec l’environnement Python activé, lancer les tests, puis le contrôle réel sur une machine équipée d’un GPU.

```powershell
python -m pytest -q -ra
python scripts/backend_integration.py
```

Le second contrôle vérifie la réponse exacte, la présence d’au moins 95 % du modèle en VRAM et les tests dépendants d’Ollama. Pour les tests facultatifs, installer `llama-index-core==0.14.26` dans un environnement séparé. Pour l’interface, lancer `npm run test:run` depuis `web-ui/`.

## Repères

- [Backend](agent/) et [serveur](server.py)
- [Tests Python](tests/), [protocole de validation](docs/BACKEND_TESTING.md) et [scripts](scripts/)
- [Ingestion](docs/DOCUMENT_INGESTION.md) et [restauration après incident](docs/RESTORE_RECOVERY.md)
- [Portée de la mémoire](docs/MEMORY_POLICY.md), [maintenance](docs/MEMORY_MAINTENANCE.md) et [validation](docs/MEMORY_VALIDATION.md)
- [Feuille de route du backend](docs/BACKEND_AUDIT_ROADMAP.md) et [plan mémoire](docs/MEMORY_IMPROVEMENT_PLAN.md)
- [Interface](web-ui/) et [licence](LICENSE)
