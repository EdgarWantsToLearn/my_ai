# Phase 16.4 — Maintenance Windows, Python 3.11 x64

Les essais utilisent une copie du code sans .env, données ni historique Git.
Garder le backend de production arrêté. Utiliser Ollama en boucle locale avec
qwen3:4b-instruct et nomic-embed-text pour les contrôles GPU. Exécuter depuis
la racine de la copie, avec uv et deux dossiers d'environnement neufs.

## Installation et mise à jour

```powershell
uv venv --python 3.11 .venv-base
uv pip sync --python .venv-base\Scripts\python.exe --only-binary :all: constraints-win311.txt
uv pip check --python .venv-base\Scripts\python.exe
.venv-base\Scripts\python.exe scripts/quality.py
uv venv --python 3.11 .venv-trial
uv pip sync --python .venv-trial\Scripts\python.exe --only-binary :all: constraints-win311.txt
uv pip freeze --python .venv-trial\Scripts\python.exe | Set-Content -Encoding ascii before.txt
```

Arrêter à la première erreur. Le fichier constraints-win311.txt contient les
106 versions testées, y compris les dépendances indirectes. Les distributions
restent à télécharger. La version de grpcio retenue est 1.76.0 pour cet environnement.
Ne pas désactiver le contrôle d'intégrité Windows.

Pour reproduire la mise à jour testée, copier before.txt en candidate.txt et
remplacer uniquement les versions de fastapi (0.168.4), uvicorn (0.58.0),
pypdf (7.4.2) et pylint (4.2.1). Ne jamais synchroniser l'environnement actif
avec une liste expérimentale. La synchronisation retire les paquets absents.

```powershell
uv pip sync --python .venv-trial\Scripts\python.exe --only-binary :all: candidate.txt
uv pip check --python .venv-trial\Scripts\python.exe
.venv-trial\Scripts\python.exe -m pytest -q tests/test_phase16_4.py tests/test_server.py tests/test_main.py
.venv-trial\Scripts\python.exe scripts/quality.py
```

## Retour arrière

```powershell
uv pip sync --python .venv-trial\Scripts\python.exe --only-binary :all: before.txt
uv pip check --python .venv-trial\Scripts\python.exe
Compare-Object (Get-Content before.txt) (uv pip freeze --python .venv-trial\Scripts\python.exe)
.venv-trial\Scripts\python.exe scripts/quality.py
.venv-trial\Scripts\python.exe -m pytest -q -s tests/test_phase16_maintenance.py
```

La comparaison doit être vide. Vérifier que le test GPU est passé et non ignoré.
Le test lance les commandes depuis un dossier distinct et travaille exclusivement
sur une base temporaire. Il contrôle l'aperçu, la sauvegarde, la suppression,
la restauration, la récupération sans incident en attente et les réponses de Qwen.
Revenir aux paquets précédents ne restaure aucune donnée. Pour une restauration
de base, suivre [la procédure de reprise](RESTORE_RECOVERY.md).
