# Restaurer la mémoire locale de Gnosis

Ces commandes se lancent depuis la racine du dépôt avec l’environnement Python du projet. Arrêter le serveur, la console, les imports et les autres commandes de maintenance avant toute opération. Garder un seul opérateur sur la base. Ne jamais tester une restauration sur les données personnelles pour vérifier une installation.

## Procédure normale

1. Vérifier l’espace disponible. Conserver assez de place pour la copie, les écritures temporaires de Chroma et l’ancienne base. Le test de place libre est une estimation minimale.
2. Exécuter `python backup.py backup`, puis `python backup.py list`. Les sauvegardes les plus récentes viennent en premier. La rotation en conserve cinq dans `data/backups/`.
3. Identifier la copie souhaitée. La commande `python backup.py restore 1` restaure la plus récente. Remplacer 1 par son numéro si nécessaire. Une sauvegarde ancienne peut réintroduire des souvenirs oubliés depuis.
4. Attendre la fin du contrôle au chemin définitif avant de redémarrer. Les codes de sortie sont 0 pour un succès, 1 pour un échec opérationnel et 2 pour des arguments invalides.
5. Redémarrer le backend, vérifier `/ready`, puis demander un fait et un document connus. Les contrôles hors ligne utilisent les vecteurs stockés et ne démontrent pas à eux seuls la disponibilité d’Ollama.

La restauration vérifie les empreintes des fichiers lorsqu’un manifeste est présent, SQLite, les générations documentaires et des recherches vectorielles filtrées. Un processus séparé ferme ses handles avant chaque déplacement. Les requêtes alternent les collections pour tester la réouverture des segments. Le contrôle final s’effectue après le déplacement. Une base refusée à ce stade est isolée sous `data/chroma_db.failed-*`. La base antérieure est remise en place et vérifiée quand elle existe.

## Après un arrêt brutal

- Arrêter les processus restants. Vérifier qu’aucune restauration n’est encore en cours. Ne pas supprimer le journal `data/chroma_db.restore-pending`.
- Exécuter `python backup.py recover`. Tant que le journal existe, l’ouverture normale par Gnosis est bloquée pour éviter de créer une base vide entre deux renommages.
- Si une base existait avant l’opération, la récupération privilégie cette version. Sans base précédente, elle vérifie la copie installée ou reprend la copie préparée si elle est encore disponible. La commande est sans effet sans journal.
- Si la récupération échoue, garder le backend arrêté. Conserver le journal et tous les dossiers de récupération sur un support privé avant toute analyse. Vérifier l’espace disque, les droits et les fichiers verrouillés. Ne pas éditer SQLite, effacer l’index ni supprimer le journal à la main pour forcer le démarrage.
- Les dossiers `chroma_db_before_restore_*`, `chroma_db.restore-*` et `chroma_db.failed-*` peuvent contenir des données privées. La rotation des cinq sauvegardes ne les efface pas. Vérifier la reprise et archiver les copies nécessaires avant un nettoyage volontaire.

## Reproduire les validations

```powershell
python -m pytest -q -ra tests/test_backup_safety.py tests/test_phase8_4.py tests/test_phase10_cache.py tests/test_phase10_restore.py tests/test_phase10_recovery.py
python scripts/restore_cycles.py --cycles 20
```

Le second contrôle requiert Ollama avec les deux modèles configurés et un GPU. Chaque cycle crée des données synthétiques, ferme Chroma avant copie, restaure, puis redémarre dans un processus neuf. Il vérifie la séparation A/B, la correction, l’oubli, la provenance documentaire et les trois réponses WebSocket. La première erreur arrête la série. Ce sont des ouvertures à froid de la base. Ollama peut garder son modèle en mémoire entre deux cycles.

Sous Windows, Chroma 1.5.9 calcule son cache HNSW à partir du plafond de flux de la bibliothèque C. Gnosis porte ce plafond à 2 048 pour le processus si nécessaire, sans changer Windows ni les fichiers d’index. Sur la copie d’audit, le parcours knowledge → corrections → knowledge échouait avec un plafond de 512, même avec des vecteurs fournis directement. Le test de 1 100 vecteurs vérifie aussi un index dépassant le seuil de synchronisation usuel. Réévaluer ce réglage à toute mise à jour de Chroma.

Un arrêt forcé du processus n’équivaut pas à une perte électrique. Le journal ne protège ni d’une panne matérielle ni d’une modification par un autre programme pendant la maintenance.
