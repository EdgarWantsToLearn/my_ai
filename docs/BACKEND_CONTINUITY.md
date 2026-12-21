# Continuité du backend Gnosis

## Contrat WebSocket

Employer un `request_id` unique par trame. Les messages, reprises et commandes
mémoire partagent le délai de 120 s à compter de la réception, attente comprise.
Les commandes de contrôle `reset` et `interrupt` peuvent interrompre ce traitement.
Une interruption réussie produit un événement `info` pour la commande et un
`done` de motif `interrupted` pour la cible. Une commande mémoire en échec
récupérable produit une erreur attribuée à sa propre requête. Une lecture de
mémoire pendant une approbation ne consomme pas la réponse attendue.

À la fermeture de l'application, les sessions sont annulées avant la fermeture du
client HTTP partagé. Une session encore connectée peut recevoir le code 1012 et
doit se reconnecter. Si l'initialisation de l'agent échoue, le code 1013 invite à
réessayer ultérieurement. Une déconnexion physique peut empêcher la réception du
dernier événement. Vérifier les mutations ambiguës avec `operation_status`.

## Capacité et délais

Un processus admet quatre requêtes actives. Une demande supplémentaire peut
recevoir `overloaded`. Six travailleurs sont réservés au stockage. Une demande
qui attend une place au-delà de cinq secondes peut recevoir `memory_unavailable`.
Une génération à la fois utilise le GPU par boucle serveur. Les commandes et les
recherches déléguées partagent les places de stockage. La durée d'attente et la
fin de l'attente sont enregistrées dans les traces sans contenu des requêtes.

L'annulation de la coroutine libère la place de requête. Un appel de stockage
déjà démarré conserve sa place de travail jusqu'à sa sortie. Les délais de requête
Chroma sont configurés à 30 s. Le client d'embeddings Ollama a son propre délai.
Un blocage dans du code natif qui ignore ces délais nécessiterait une isolation
par processus pour garantir son interruption forcée.

## Reproduire les mesures

Avec le service Ollama actif, lancer `python scripts/continuity_benchmark.py`
depuis la racine du dépôt. Le script crée une base et des fichiers temporaires.
Après préchauffage, trois scénarios sont lancés à une, deux puis quatre connexions.
Ils couvrent un calcul, une recherche en mémoire et une lecture de fichier.
Les temps incluent le transport WebSocket local via TestClient et excluent
l'attente humaine. Le client refuse un événement après la fin d'un identifiant
et attend une commande de contrôle pour détecter les doublons en file.

Sur la RTX 2070 Super sous Windows, le premier passage sans limite de stockage
a mesuré 3, 6 et 12 appels mémoire simultanés. Avec les limites, le pic était
de 3, 6 et 6. Sur les sept calculs, le premier texte médian était à 0,56 s.
Sur les 21 demandes, le p95 total était à 3,08 s. Ces mesures ponctuelles ne
garantissent pas la latence des générations longues.
