---
title: "Frictionless Security : trouver l'équilibre entre Infosec et DevEx"
date: 2026-12-22
summary: "Comment garder les choses sûres sans ajouter de friction pour les développeurs."
tags: ["security", "developer-experience", "republished", "frictionless"]
draft: false
---
Voici le premier article de la série Frictionless, autrement dit « sans
friction ». Je l'ai écrit en 2023, et il a d'abord été publié, en anglais, sur
[le blog de Container Solutions](https://blog.container-solutions.com/frictionless-security-balancing-infosec-and-devex)
le 3 mars 2023 ; cette version reste la référence. Il est aussi devenu une
conférence, à 4Developers, à Varsovie. Je le republie ici avec son
illustration, quelques coquilles et un lien cassé en moins, parce qu'il me
semblait pertinent à l'époque et qu'il l'est toujours autant aujourd'hui.
Et, pour la première fois, il existe en français, ce qui compte beaucoup
pour moi : il devient ainsi accessible au plus grand nombre dans la région
où je vis.

Depuis, l'IA a bouleversé le travail quotidien en cybersécurité. Pourtant,
les principes de cet article tiennent toujours : le chemin sûr devrait être
le plus simple.

Merci encore à Container Solutions, qui m'a laissé publier ce genre
d'articles, et m'y a même encouragé, avec l'aide d'un éditeur et d'un
illustrateur professionnels. Ça a été une très belle expérience.

Un mot sur la série. Frictionless aborde des sujets différents, chacun assez
abstrait pour bien vieillir et assez concret pour servir dès le lundi
matin. L'idée est d'écrire une série qui tienne encore dans quelques années.
En relisant aujourd'hui les deux articles de 2023, je crois que c'est le
cas pour eux, et je ferai de mon mieux pour que ce soit aussi le cas pour
les suivants.

[L'ergonomie]({{< relref "/posts/frictionless-ergonomics" >}}) vient ensuite. Après, sans se presser : la sécurité à l'ère de
l'IA, l'apprentissage, l'IA, les plateformes et la prise de notes, sans
friction, bien sûr. Mais d'abord, voici là où tout a commencé : l'article
tel qu'il a été publié en 2023.

![Une personne et un cadenas qui font de la luge ensemble, bras en l'air](hero.png)

Trouver l'équilibre entre la sécurité de l'information (Infosec) et une
bonne expérience développeur (DevEx) est un enjeu essentiel pour les
entreprises d'aujourd'hui. L'Infosec est indispensable pour protéger les
données sensibles et la propriété intellectuelle, et une bonne DevEx aide à
augmenter la productivité et la satisfaction des employés, et donc aussi à
les garder. Quand l'équilibre n'est pas tout à fait le bon, on voit
apparaître des ressources informatiques non approuvées, ce qu'on appelle le
*Shadow IT*, un vrai défi à la fois pour l'Infosec et pour la DevEx.

## Le *Shadow IT* : bienvenue du côté obscur

Le *Shadow IT* désigne les ressources informatiques créées par des employés
et qui ne font pas partie de l'inventaire officiel. Elles sont créées sans
l'accord du service informatique, voire à son insu. Ça peut aller de
simples applications et outils logiciels jusqu'à une infrastructure
informatique complexe, et ça peut aussi inclure des appareils physiques
comme des smartphones et des ordinateurs. Le *Shadow IT* naît souvent
d'employés qui cherchent à résoudre un problème précis, ou à être plus
productifs, avec des outils que le service informatique ne propose pas ou
n'a pas approuvés.

Les processus et les cadres de l'entreprise, surtout en matière d'Infosec,
ne sont pas toujours les plus pratiques à suivre. Qui ne s'est jamais
retrouvé face à une tâche qui aurait dû être simple, et qui s'est révélée
incroyablement compliquée à cause des restrictions de l'entreprise ? Dans
ces cas-là, on se retrouve face à un dilemme : faut-il suivre les normes et
les procédures, même si ça veut dire ne pas livrer à temps, ou trouver une
solution « créative » pour arriver à ses fins ? La deuxième option peut
sembler raisonnable, mais que se passe-t-il si elle fait entrer, sans le
vouloir, un malware dans l'infrastructure de l'entreprise ?

La première étape pour éviter ce genre de problème, c'est de travailler
avec les employés pour comprendre pourquoi ils voudraient se tourner, ou se
tournent déjà, vers le *Shadow IT*. Peut-être ont-ils l'impression, à tort
ou à raison, que les outils existants sont trop lourds ou ne répondent pas
à leurs besoins. On peut exagérer les différences, mais il est tout aussi
vrai que des personnes différentes ont des besoins différents, surtout dans
une entreprise avec plusieurs départements. Quand on n'en tient pas compte,
ces différences peuvent mener à de la frustration.

En répondant à ces préoccupations et en améliorant l'offre informatique
officielle, les entreprises peuvent réduire la tentation d'utiliser des
outils non autorisés. Lors de son récent WTFinar
[*Designing for Habitability*](https://blog.container-solutions.com/wtfinar-with-transcript-designing-for-habitability),
Sam Newman a expliqué qu'il est aussi important de proposer des solutions
aux employés plutôt que d'essayer de les forcer à suivre une voie précise.
Ainsi, la solution proposée sera meilleure, puisqu'elle devra être pensée
comme un produit qui vise un objectif précis, et les employés seront plus
enclins à l'utiliser vraiment. Comme le dit Sam :

« Développez votre plateforme interne exactement comme vous développeriez
un produit destiné à vos clients. Parlez aux gens, comprenez ce qu'ils
veulent, vendez-leur, aidez-les à comprendre pourquoi vous pourriez les
aider. Et si vous n'arrivez pas à leur faire comprendre pourquoi vous
pouvez les aider, c'est peut-être que vous ne les aidez pas, et il faut
changer ce que vous faites. »

Standardiser les solutions technologiques peut aider les organisations à
offrir un environnement informatique cohérent et sûr, avec un bon support
pour les employés. Ça facilite aussi la gestion du côté informatique. Mais,
comme je l'ai dit plus haut, trop de standardisation, surtout quand elle
est imposée d'en haut ou à travers les départements, peut créer une
frustration qui finira par faire partir les développeurs. Dans certains
cas, la meilleure solution peut être d'accepter certains outils ou
appareils du *Shadow IT* et de les intégrer au paysage informatique
officiel. Ça peut vouloir dire adopter et prendre en charge un outil
jusque-là utilisé de façon officieuse, ou autoriser l'utilisation de ces
outils ou appareils sans que l'entreprise les gère directement, autrement
dit sans aucun support informatique.

Bien sûr, chaque fois qu'une entreprise décide d'accepter le *Shadow IT*,
elle doit le faire de façon à garantir la sécurité et le respect des
réglementations qui s'appliquent. Ça peut vouloir dire fixer des règles sur
les outils et appareils du *Shadow IT* qui sont autorisés et ceux qui ne le
sont pas, et surveiller et auditer leur utilisation pour s'assurer que les
données sensibles ne sont pas mises en danger. Ces règles et ces politiques
doivent être communiquées aux employés, et appliquées pour garantir leur
respect. Ainsi, une entreprise pourrait autoriser ses employés à utiliser
leurs appareils personnels pour le travail, mais seulement si ces appareils
respectent certaines normes de sécurité, comme être protégés par un mot de
passe et chiffrés.

## L'importance de la formation

Vous vous dites peut-être que tout ça est très joli en théorie, mais qu'en
réalité, certains processus un peu pénibles sont inévitables. Et vous avez
entièrement raison !

Il faut reconnaître que l'Infosec et la DevEx ne vont pas toujours
parfaitement dans le même sens. Il arrive que les mesures de sécurité
doivent être plus strictes qu'on ne le voudrait, par exemple quand on
manipule des données sensibles ou qu'on doit respecter des exigences
réglementaires. Dans ces cas-là, il est important de communiquer clairement
avec les employés et de les aider à comprendre pourquoi ces mesures sont
nécessaires. Donner le contexte et montrer les risques qu'on court en ne
suivant pas les protocoles de sécurité peut les aider à voir l'ensemble du
tableau, et à comprendre l'importance d'un environnement sûr.

Cela dit, des explications au bon moment, c'est important, mais elles ne
seront utiles que si tout le monde dans l'entreprise a une idée générale de
ce qu'est l'Infosec, de ses grands principes et de son importance. Former
et sensibiliser aux risques du *Shadow IT*, et à l'importance de l'Infosec
en général, peut être efficace ici. Heureusement pour nous, la formation de
sensibilisation à la sécurité (la *Security Awareness Training*) est une
idée qui, lentement mais sûrement, est de plus en plus reconnue comme
essentielle pour éviter de se faire frapper par un ransomware, ou par un
autre type de fuite de données, aux conséquences potentiellement
désastreuses.

De nouvelles solutions dans le domaine proposent une approche bien plus
dynamique et intéressante que par le passé, loin de la traditionnelle
« mort par PowerPoint ». Les résultats peuvent être excellents, tout en
réduisant le temps que les employés passent en formation, en améliorant
nettement leur satisfaction et, encore une fois, en aidant à les garder.

## Le *Platform Engineering* : juste un mot à la mode ?

Dans l'industrie du logiciel, qui touche sans doute presque toutes les
entreprises aujourd'hui, au moins en partie, adopter une approche de
*Platform Engineering* pour le développement peut aider à simplifier le
processus tout en intégrant la sécurité et la conformité dès le départ. En
intégrant la sécurité dans le pipeline de développement, les équipes
peuvent repérer les vulnérabilités plus tôt et éviter de coûteuses
reprises plus tard, ce qu'on appelle plus couramment le *Shift Left*.

Alors, on dirait que ça améliorerait à la fois la DevEx et l'Infosec,
non ? Non ?

Tout à fait ! Mais, comme vous vous en doutez, il y a quand même un hic.
(désolé)

D'abord, clarifions un peu les choses. Qu'est-ce que le *Platform
Engineering* ? Pourquoi ne parle-t-on pas de DevOps ? Il n'y a pas encore
de consensus sur une définition précise de ces termes, et chacun peut les
comprendre un peu différemment. Pour cet article, on définira le DevOps
comme une approche du développement qui vise à améliorer la collaboration
et la communication entre les équipes de développement (Dev) et
d'exploitation (Ops) d'une organisation. C'est un ensemble de pratiques et
de valeurs culturelles qui permettent aux équipes de mieux travailler
ensemble, pour livrer des applications et des services logiciels
rapidement, de façon fiable et avec une grande qualité, grâce, entre autres,
à l'automatisation. Le *Platform Engineering*, lui, sera défini comme une
pratique qui prolonge le DevOps : concevoir, construire et maintenir
l'infrastructure et les systèmes de base qui permettent de développer et de
livrer des applications et des services logiciels. Ça comprend la
conception et la mise en place du matériel, des systèmes d'exploitation,
des réseaux, des bases de données et du middleware, ainsi que le
déploiement, la configuration et la surveillance de ces systèmes. Son but
est de créer une plateforme fiable, évolutive et sûre, qui peut soutenir la
livraison d'applications et de services logiciels dans toute
l'organisation.

Mais alors, où est le hic ? Tout ça a l'air génial !

Tout ça en a l'air, et ça l'est, si c'est bien mis en place. Mais y arriver
n'est pas simple.
[Comme pour tant de choses dans le *Cloud Native*](https://blog.container-solutions.com/cloud-native-is-about-culture-not-containers),
il ne suffit pas de changements techniques, il faut aussi des changements
culturels. Comme vous pouvez l'imaginer, des changements de cette ampleur
sont toujours un défi, et peuvent ressembler à l'ascension de l'Everest
quand on essaie de les mettre en place dans des entreprises anciennes
ou grandes, voire les deux, qui ont déjà (beaucoup) de processus et de
pratiques en place. Si c'est votre cas, je vous recommande vivement de
lire le livre
[*Cloud Native Transformation*](https://web.archive.org/web/20230327011345/https://www.container-solutions.com/oreilly-cloud-native-transformation-ebook),
de Michelle Gienow et des cofondateurs de Container Solutions, Pini Reznik
et Jamie Dobson. Au moment où j'écris ces lignes, il est disponible en
téléchargement gratuit.

Mettre en place des outils et des processus d'automatisation qui intègrent
l'Infosec peut alléger le fardeau des contrôles de sécurité manuels et
permettre aux développeurs de se concentrer sur leur vrai travail. Proposer
des outils et des interfaces de sécurité faciles à utiliser aide les
employés à suivre les protocoles de sécurité et à rester en conformité.

Enfin, il est important de mesurer l'efficacité de toute initiative
d'Infosec ou de DevEx, et de l'ajuster si nécessaire. Des retours réguliers
des employés et des parties prenantes peuvent aider à repérer ce qui peut
être amélioré, et les données sur les incidents de sécurité et les
indicateurs de DevEx aident à suivre les progrès et à repérer les
tendances.

Quand il s'agit d'équilibrer l'Infosec et la DevEx, il faut garder en tête
que les deux ne s'excluent pas. En fait, elles peuvent, et devraient, se
compléter. Trouver le bon équilibre demande une approche collaborative, qui
implique toutes les parties prenantes, du service informatique aux
responsables métier, jusqu'aux utilisateurs finaux. En travaillant ensemble
et en gardant le dialogue ouvert, les entreprises peuvent créer un
environnement informatique à la fois sûr et souple, qui soutient la DevEx
tout en limitant les risques liés à l'Infosec.

Le chemin vers cet équilibre est une quête périlleuse, mais elle en vaut la
peine, et elle ouvre la voie à des journées sans douleur.
