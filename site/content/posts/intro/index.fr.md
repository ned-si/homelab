---
title: "Enfin sorti du backlog"
date: 2026-12-04
summary: "Salut, moi c'est Julien. Un homelab, deux articles et quelques conférences plus tard, ce site est enfin sorti de mon backlog. Voici comment, et de quoi parlera ce blog."
tags: ["meta", "homelab", "ai"]
---

Avez-vous, vous aussi, une liste de choses à faire « un jour, quand il y
aura le temps » ? Le genre de liste qui ne fait que s'allonger ?

Sur la mienne, il y avait ce site. Depuis des années.

Salut, moi c'est Julien, nedsi sur la plupart d'internet, et vous lisez le
premier article d'un blog qui est enfin sorti de mon backlog. À la fin,
vous saurez comment il en est sorti, et ce qui vient ensuite.

## Tout a commencé avec des photos

Il y a quelques années, je me suis mis à bricoler un homelab, un bien grand
mot pour dire qu'on fait tourner ses propres services à la maison. Deux de
mes raisons venaient du travail. Je voulais un endroit pour tester des
technologies que je ne pouvais pas utiliser là-bas, et je voulais voir
jusqu'où on pouvait automatiser la façon de les faire tourner, ce qui
n'était pas évident à essayer au boulot non plus.

La troisième raison venait de la maison. J'avais besoin de quelques
services, et le tout premier, c'était un moyen de partager les photos de ma
fille avec le reste de la famille. Il fallait que ce soit simple à utiliser, et gratuit pour eux.

Alors oui, bien sûr, Google Photos fait ça, et très bien, jusqu'au jour où
l'espace gratuit est plein. J'aimais aussi l'idée que ces photos restent à
la maison, sous mon propre contrôle. Aujourd'hui, elles sont dans
[Immich](https://immich.app/), sur le homelab.

## L'écrire, puis le dire tout haut

Entre-temps, je me suis aussi mis à écrire sur des sujets qui me
passionnent, et que je voyais rarement traités de la façon dont je les
voyais. En effet, je ne pense pas que ça vaille la peine de répéter ce qu'on
trouve déjà partout sur internet. Mon but était d'apporter un autre regard
sur des idées qui, d'après ce que je voyais, étaient souvent comprises
d'une façon parfois sous-optimale, et parfois simplement différente de la
mienne.

J'ai eu la chance de travailler avec un vrai éditeur professionnel et un
vrai illustrateur professionnel, puisque les articles ont été publiés (en
anglais) sur le blog de Container Solutions. L'un,
[Frictionless Ergonomics](https://blog.container-solutions.com/switching-to-an-ergonomic-keyboard),
parle d'ergonomie au bureau, en mettant l'accent sur le passage à un
clavier ergonomique. L'autre,
[Frictionless Security](https://blog.container-solutions.com/frictionless-security-balancing-infosec-and-devex),
parle de l'équilibre entre la sécurité et l'expérience développeur.

J'ai aussi eu la chance d'être encouragé à donner des conférences sur les
mêmes sujets, ce que j'avais toujours eu envie d'essayer. Ça m'a emmené à
Varsovie et à Londres.

C'était vraiment bien, mais c'était aussi vraiment difficile ! La
leçon principale : parler d'un sujet qui vous passionne, c'est facile.
Donner une conférence à la fois captivante et percutante, sans avoir l'air
de réciter, c'est vraiment très difficile, et ça demande beaucoup de temps
et de pratique. Il faut savoir exactement quoi dire et quand, tout en se
laissant assez de liberté pour que ça paraisse naturel. Ou au moins en
donner l'impression. Je ne sais toujours pas laquelle des deux est la
bonne.

Mais le plus gratifiant est venu après. Des gens sont venus me voir à la
fin de la conférence, ou plus tard dans la journée pendant l'événement,
pour me dire que ça leur avait donné le coup de pouce qui leur manquait.
Ils avaient une idée en tête depuis un moment, sans jamais passer à
l'action, et maintenant ils se lançaient.

## Et puis, la vie

Pendant ce temps, le homelab est resté assez... basique. Longtemps. Le
même matériel qu'aujourd'hui, et ça tournait bien, mais tout était plus
simple : Ubuntu sur les noeuds, Kubernetes installé avec kubeadm, un
pipeline CI/CD classique en push plutôt qu'un vrai GitOps, peu
d'observabilité, et les sauvegardes des bases de données ? N'en parlons
pas.

Il y a eu la vie, tout simplement, et le temps manquait. La façon dont je
voulais construire les choses n'aidait pas non plus. Un homelab exploité de
cette manière est un projet d'automatisation comme un autre : une fois bien
mis en place, c'est génial et ça tourne presque tout seul. Mais le mettre
en place correctement demande beaucoup de temps et d'efforts. Et le temps,
comme je le disais, manquait.

## Qu'est-ce qui a changé cette année ?

Cette année, tout ça a changé.

L'IA en soi n'est pas nouvelle pour moi. J'ai longtemps utilisé le
*machine learning* pour le *detection engineering*, à l'époque où je
faisais du conseil sur l'Elastic Stack, et j'ai sauté dans le wagon des LLM
dès la sortie de ChatGPT (prudemment). Savoir si tout ça est une bonne ou
une mauvaise chose, ce n'est pas le sujet ici : ça mérite un article à part
entière, voire dix.

Ce que je peux dire, c'est que cette année a marqué une vraie percée dans
le genre de tâches qu'on peut confier à l'IA. Alors j'ai ouvert le backlog,
j'ai passé en revue toutes les idées qui y attendaient, et je m'y suis
attaqué.

Entendons-nous bien : ça ne veut pas dire que je me suis tourné les pouces
en laissant les machines tout faire. Je travaille avec des agents IA comme
un *tech lead* travaille avec une équipe d'ingénieurs : je décide de ce qui
est construit et pourquoi, je relis, je dis non (assez souvent), et ce sont
eux qui tapent l'essentiel. C'est aussi devenu le terrain de jeu parfait
pour le *spec-driven development*, qui est, j'en suis convaincu, LA façon
de travailler avec l'IA aujourd'hui. Le sujet mérite son propre article, à
paraître très bientôt™.

## Alors, qu'est-ce qui en est sorti ?

- **Ce site et ce blog**, évidemment.
- **Le homelab, reconstruit proprement.** Un homelab surconçu, pour le fun,
  exploité comme une petite plateforme de production. Tout est dans git, le
  CI est le seul arbitre, les sauvegardes passent un test de restauration
  chaque semaine, chaque application a un objectif de disponibilité, et mon
  téléphone ne vibre que lorsqu'une personne doit vraiment intervenir. Des
  agents IA écrivent la plupart des changements par pull requests ; c'est
  moi qui décide de ce qui est construit.
- **Un [dashboard en direct](https://homelab.nedsi.io/fr/)** du homelab,
  avec sa disponibilité, le cluster, les sauvegardes et les métriques de
  livraison, en chiffres.
- **Un [Tech radar](https://techradar.nedsi.io/fr/)** de ce qui est
  utilisé, essayé, gardé à l'oeil ou écarté dans le homelab, chaque fois
  avec sa raison.
- **Des [partitions de batterie](https://charts.nedsi.io/fr/)**, écrites
  *as code*, parce que loin du clavier, je joue de la batterie.
- **Un serveur [Jamulus](https://jamulus.io/)**, pour faire de la musique
  ensemble, en direct, chacun de son côté.
- **Les services pour la famille**, derrière un seul compte : photos, films
  et séries, livres, documents, recettes et domotique.

Voilà donc ce que vous trouvez ici. [nedsi.io](https://nedsi.io/fr/) est la
porte d'entrée : elle liste les projets et renvoie vers tout le reste. Ce
[blog](https://blog.nedsi.io/fr/), c'est là que j'en parle. Les services de
la famille restent privés, bien sûr, mais tout le reste est en libre accès,
jusqu'à la [configuration du homelab lui-même](https://github.com/ned-si/homelab)
(les secrets en moins, promis).

## Et ce blog, alors ?

Eh bien, il y a cette présentation, à laquelle vous avez presque survécu.
La suite tient en deux points.

D'abord, la série Frictionless. Les deux articles existants seront
republiés ici, pour qu'ils soient au même endroit que le reste, puis la
série continuera avec les chapitres suivants. Certains étaient prévus depuis
longtemps, d'autres sont nouveaux, et je m'en réjouis d'avance.

Ensuite, des articles divers, quand j'aurai quelque chose à dire qui me
semble valoir la peine d'être partagé. Ça pourrait être l'IA et les centres
de données, un sujet sur lequel tout le monde a un avis ces temps, ou
quelque chose de plus technique sur un outil précis, comme
[Shirudo](https://openai.com/index/introducing-shirudo/), qui protège les
systèmes Linux sans les arrêter, le temps qu'un correctif arrive.

Le tout en anglais et en français.

Pourquoi en français, alors que la tech parle anglais ?

Bonne question. Je pense vraiment que l'anglais est absolument
indispensable pour tout ce qui touche à la tech. Le monde entier y
contribue dans cette langue : recherche, outils, articles, conférences, et
j'en passe. Cela dit, je pense aussi que les gens de chez nous qui ne le
parlent pas devraient quand même pouvoir lire ce que je partage ici, pour
deux raisons.

La première, c'est que dans l'informatique professionnelle, la Suisse a
tendance à n'accueillir les nouvelles pratiques que des années après
qu'elles ont fait leurs preuves ailleurs. On a beaucoup de qualités, mais
être des *early adopters* n'en fait pas partie. La deuxième, c'est que les
gens qui ne sont pas du métier, par ici, pourraient eux aussi profiter
d'articles sur la tech écrits avec des mots simples, par quelqu'un qui
comprend ces sujets et qui travaille dans le domaine. Et par quelqu'un qui
n'a aucun intérêt à aller chercher le titre choc, auquel certains médias
semblent avoir du mal à résister. J'aimerais apporter un autre regard sur
les choses, par ici.

Un mot sur la façon dont ce blog est écrit, puisqu'il a été question d'IA :
j'en écris l'essentiel moi-même. L'IA est mon éditeur, mon relecteur et mon
traducteur, et tout ce qu'elle touche est vérifié, puis retouché à la main
si besoin.

## Zéro lecteur ? Ça me va.

Et ne nous voilons pas la face : la plupart de ce qui atterrira ici aura
peut-être exactement zéro lecteur. Ce n'est pas grave. Le but, c'est de
publier des trucs, rien que pour le plaisir. Et qui sait, peut-être qu'un
jour une IA en reprendra une partie pour répondre à la question de quelqu'un
sur ces sujets.

Alors qui que vous soyez, humain ou machine : bienvenue. Si vous êtes
humain, vous êtes peut-être bien le lecteur numéro un. Dans tous les cas, le
backlog a enfin une ligne de moins.
