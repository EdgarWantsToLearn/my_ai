# Suivi des mutations du backend

Chaque trame WebSocket utilise un nouveau `request_id`. Pour une mutation, choisir un
`operation_id` unique et stable, par exemple un UUID. Par défaut le backend prend
le premier `request_id`. Réutiliser cet identifiant pour une approbation ou une
nouvelle tentative de la même action. Une approbation peut aussi l'omettre sur
la même connexion. Une opération correspond à une seule mutation.

```json
{"request_id":"r1","operation_id":"job1","message":"Enregistre AUDIT-783 dans synthese.txt"}
{"request_id":"r2","operation_id":"job1","message":"oui"}
{"request_id":"r3","command":"operation_status","operation_id":"job1"}
```

Le flux utilise `operation_state`. La réponse à la commande utilise `state`.
Les états `pending` et `running` indiquent une attente et une exécution.
`committed` signale la validation, `cancelled` une annulation et `failed` un échec.
En cas de résultat `unknown`, consulter de nouveau le statut puis vérifier la
ressource avant toute nouvelle décision. Un arrêt brutal entre une mutation
et la confirmation SQLite peut laisser durablement ce statut. Le backend refuse
alors de rejouer automatiquement la mutation.

Le journal SQLite de la mémoire suit les mutations de faits et les écritures
de fichiers dès leur réservation. Une demande refusée avant exécution peut
donner `not_found`, tout comme une demande encore en attente d'approbation.
La commande ne restitue pas les conversations. Une publication documentaire
utilise son propre manifeste et reprend les invalidations au démarrage.

Pour un seul processus backend, les lectures et écritures de fichiers sont
sérialisées. Après une interruption, le prochain accès via le backend termine
la récupération du couple fichier et sauvegarde. Un programme externe peut
observer un état intermédiaire. Ne pas supprimer les dossiers `.my_ai_txn_*`
pendant la récupération. Les essais couvrent un arrêt du processus sous
Windows. La résistance aux coupures électriques et Linux restent à vérifier.
