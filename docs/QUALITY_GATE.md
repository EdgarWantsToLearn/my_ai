# Mesure de qualité du backend

## Contrôles hébergés

Le workflow CI conserve Windows et Linux et les groupes fast, chroma et optional.
Chaque groupe publie un résumé JSON des noms de tests, y compris les tests ignorés.
Les sorties de console et les traces du rapport JUnit restent hors du fichier publié.
Les essais locaux avec Ollama sont séparés. Le dépôt ne lance pas de code issu
d'une demande de fusion sur une machine GPU personnelle.

## Contrôles locaux

Depuis la racine du dépôt, avec Python 3.11, les dépendances du backend, Ollama,
Qwen et les embeddings installés, exécuter les commandes séparément. La première
fait une lecture de contrôle. Les suivantes produisent des rapports cumulatifs.
Choisir un nouveau répertoire pour chaque version.

```powershell
python scripts/quality.py
python scripts/quality.py --report quality-reports/v1/50.json
python scripts/quality.py --size 100 --previous quality-reports/v1/50.json --report quality-reports/v1/100.json
python scripts/quality.py --size 200 --previous quality-reports/v1/100.json --report quality-reports/v1/200.json
```

Le pilote S0 couvre huit cas simples ou de code, dix de fichiers, six mixtes,
huit multi-tours, dix de mémoire et huit incidents. Les séries S1 à S3 sont des
variantes réservées, avec d'autres données et plusieurs tâches différentes.
Les 200 identifiants ne représentent pas 200 types de tâches indépendants.
La génération est réelle mais les pannes de stockage sont injectées. Les tests
de concurrence et de restauration approfondis restent disponibles séparément
dans les scripts dédiés. Aucun import des fichiers personnels n'est nécessaire.

Une approbation appartient au scénario d'origine. Le vérificateur utilise les
octets des fichiers, les valeurs des faits, les événements reçus et, pour les
fonctions demandées, la compilation et une comparaison de structure syntaxique.
Il n'exécute pas de code généré. Une autre implémentation correcte peut demander
un examen manuel. La classification du premier défaut est une aide au diagnostic.

Une nouvelle tranche exige un rapport complet de même version et configuration,
au moins 45 réussites dans chaque groupe de 50 et aucune anomalie d'intégrité.
La détection d'une mutation inattendue ou deux dépassements consécutifs
interrompent la campagne. Le délai indépendant du client est de 40 s par trame.
Le rapport conserve les identifiants restant à lancer. Un rejeu ciblé n'efface
aucun résultat précédent.

```powershell
python scripts/quality.py --replay S0-22 S0-30 --report quality-reports/v1/replay.json
```

Les rapports locaux contiennent les consignes et réponses synthétiques,
les outils disponibles et proposés, les événements d'exécution, les durées
par trame et les états avant et après. Les fichiers de test sont encodés en
hexadécimal. Les chemins locaux, identifiants de faits et motifs de secrets
sont filtrés. Relire le rapport avant tout partage. Le filtrage automatique ne
permet pas d'y intégrer des données personnelles.
