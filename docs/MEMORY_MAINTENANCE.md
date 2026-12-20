# Mémoire privée de Gnosis

Chaque nouvelle connexion ouvre une session distincte. Un retour positif augmente uniquement la note de l’échange de cette session. Une publication commune exige une demande de mémoire de projet explicite. Pour rejouer une création après une coupure, réutiliser le même request_id unique, sans le recycler pour un autre fait.

Les données privées restent sur disque jusqu’à une purge volontaire. La purge par date touche aussi les données anciennes de conversations encore utiles. Choisir la date selon les besoins. Les sauvegardes ne sont pas modifiées. Les versions antérieures à la mise en place des liens de provenance peuvent contenir des copies sans lien identifiable.

## Purge hors ligne

Arrêter le backend et les autres clients de la base. Dans un interpréteur Python lancé à la racine du projet, commencer par compter les enregistrements concernés. Cet exemple prend 30 jours comme durée indicative.

```python
from datetime import datetime, timedelta
from agent.memory import Memory

memory = Memory()
cutoff = datetime.now() - timedelta(days=30)
print(memory.purge_private(cutoff))
```

Pour supprimer volontairement les échanges, corrections privées et résumés antérieurs à cette date, exécuter ensuite dans la même session Python la commande suivante.

```python
print(memory.purge_private(cutoff, confirm=True))
```

Les faits partagés et les documents importés sont exclus. Les enregistrements sans date ou sans session restent en place. La suppression se fait par lots. En cas d’interruption, relancer le décompte avec la même date avant de reprendre.
