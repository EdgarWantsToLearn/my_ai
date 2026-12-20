# Ingestion documentaire

Utiliser un seul processus à la fois sur la base Chroma locale. Arrêter le backend avant un import CLI, une copie ou une restauration. Sauvegarder la base complète avant une migration. Tester la réindexation sur une copie hors ligne et conserver la base originale pour revenir en arrière.

```powershell
python ingest.py guide.txt
python ingest.py --move-source guide.txt archive/guide.txt
python ingest.py --remove-source archive/guide.txt
```

La deuxième commande suppose que le fichier a déjà été déplacé sur disque. La troisième retire la source de l’index et laisse le fichier intact. Utiliser les mêmes chemins absolus ou le même dossier de travail. Les renommages et suppressions sont explicites. Un import de dossier ne synchronise pas les suppressions.

Les imports de fichiers, dossiers et URL préparent des fragments par lots de 32. Après une interruption, relancer la même commande. Les lots en attente sont relus et réutilisés si leur contenu correspond. Le fichier document_versions.json sélectionne les générations visibles. Le conserver avec les index. Prévoir de la place pour les deux versions pendant la préparation. Une réimportation identique peut recalculer des embeddings avant la comparaison finale.

Les anciennes sources restent lisibles sans migration automatique. Réimporter un ancien fichier avant de le déplacer ou de le retirer par ces commandes. Les échanges historiques sans référence de version ne peuvent pas être invalidés rétroactivement.

## Contrôles sur données temporaires

Les tests test_phase8_1.py à test_phase8_4.py couvrent publication, provenance, profil et restauration. Ils nécessitent Chroma et le modèle local d’embeddings. Le profil mesuré utilise nomic-embed-text, 768 dimensions et la distance cosinus. Sur trois projets fictifs, les six questions FR/EN ont trouvé la bonne source en première position et deux recherches inconnues ont été écartées. Cet échantillon ne suffit pas pour modifier les seuils en production.
