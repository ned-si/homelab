---
title: "Out of the backlog, at last"
date: 2026-12-04
summary: "Hey there, I'm Julien. A homelab, two articles and a few talks later, this site has finally made it out of my backlog. Here is how, and what this blog will be about."
tags: ["meta", "homelab", "ai"]
---

Do you have a list of things you will build "one day, when there's time"?
The kind of list that only ever grows?

Mine had this website on it for years.

Hey there, I'm Julien, nedsi on most of the internet, and you are reading
the first article of a blog that has finally made it out of my backlog. By
the end of it, you'll know how it got out, and what's coming next.

## It started with photos

A few years ago, I started tinkering with a homelab, which is a grand name
for running your own services at home. Two of my reasons came from work. I
wanted a place to test technologies I couldn't use there, and I wanted to
see how far I could automate the way they run, which wasn't easy to try at
work either.

The third reason came from home. I needed a few services, and the very
first one was a way to share pictures of my daughter with the rest of the
family. It had to be easy to use, and free for them.

Yeah, sure, Google Photos does that, and does it well, right up until the
free tier runs out of space. I also liked the idea of those pictures staying
at home, under my own control. These days, they live in
[Immich](https://immich.app/), on the homelab.

## Writing it down, then saying it out loud

In the meantime, I also started writing about topics I'm passionate about,
and that I rarely saw treated the way I saw them. Indeed, I don't think it's
worth repeating what is already everywhere on the internet. My goal was to
bring another angle to ideas I had often seen understood in a way that was
sometimes suboptimal, and sometimes simply different from mine.

I was lucky enough to have a real professional editor and a real
professional illustrator on board, as the articles were published on the
Container Solutions blog. One,
[Frictionless Ergonomics](https://blog.container-solutions.com/switching-to-an-ergonomic-keyboard),
is about ergonomics at the desk, with a strong focus on switching to an
ergonomic keyboard. The other,
[Frictionless Security](https://blog.container-solutions.com/frictionless-security-balancing-infosec-and-devex),
is about balancing security and developer experience.

I was also fortunate enough to be encouraged to give talks on the same
topics, something I had always wanted to try. That took me to Warsaw and to
London.

Oh my... How great it was, and how challenging! The main lesson: talking
about a topic you're passionate about is easy. Giving a talk that is both
engaging and impactful, without sounding like you're reciting it, is *very*
hard, and takes a lot of time and practice. You have to know exactly what
to say and when, and still leave yourself enough freedom for it to sound
natural. Or at least give that impression. I'm still not sure which one it
is.

The really rewarding part came afterwards, though. People came up to me at the end of
the talk, or later that day during the event, to tell me it had given them
the nudge they needed. They'd had an idea for a while, never acted on it,
and now they were going for it.


## Then life happened

Meanwhile, the homelab stayed quite... basic. For a long time. Same
hardware as today, and it ran fine, but everything was simpler: Ubuntu on
the nodes, Kubernetes set up with kubeadm, a classic push-based CI/CD
pipeline instead of proper GitOps, not much observability, and backups for
the databases? Let's not talk about it.

Life happened, and time was scarce. The way I wanted to build things didn't
help either. A homelab run like this is an automation project like any
other: once it is set up properly, it's fantastic and runs almost on its
own. Setting it up properly, though, takes a lot of time and effort. And
time, as I said, was scarce.

## What changed this year?

This year, all of that changed.

AI itself isn't new to me. I used machine learning for detection
engineering for a long time, back when I was consulting on the Elastic
Stack, and I jumped on the LLM wagon when ChatGPT came out (carefully).
Whether all of this is good or bad is not the topic here; that's a whole
other article, or ten.

What I will say is that this year felt like a real breakthrough in the kind
of tasks you can hand over to AI. So I opened the backlog, went through
every idea that had been waiting in there, and went for them.

Mind you, that doesn't mean I sat back and let the machines do it all. I
work with AI agents the way a tech lead works with a team of engineers: I
decide what gets built and why, I review, I say no (quite often), and they
do most of the typing. It also turned out to be the perfect playground for
spec-driven development, which I'm convinced is *the* way to work with AI
today. That one deserves its own article, coming soon™.

## So, what came out?

- **This website and this blog**, obviously.
- **The homelab, rebuilt properly.** An over-engineered homelab, for fun,
  run like a small production platform. Everything lives in git, CI is the
  only gate, backups are restore-tested every week, each app has an
  availability target, and my phone only buzzes when a person really has to
  do something. AI agents write most of the changes through pull requests;
  I decide what gets built.
- **A [live dashboard](https://homelab.nedsi.io/)** of the homelab, with its
  availability, the cluster, the backups and the delivery metrics, in
  numbers.
- **A [tech radar](https://techradar.nedsi.io/)** of what the homelab uses,
  tries, keeps an eye on and decided against, each with its reason.
- **[Drum charts](https://charts.nedsi.io/)**, written as code, because away
  from the keyboard I play the drums.
- **A [Jamulus](https://jamulus.io/) server**, to play music together live
  from different places.
- **The household services**, behind one login: photos, films and series,
  books, documents, recipes and home automation.

So this is what you have here. [nedsi.io](https://nedsi.io/) is the front
door: it lists the projects and links to everything else. This
[blog](https://blog.nedsi.io/) is where I write about them. The household
services stay private, of course, but everything else is out in the open,
down to the [configuration of the homelab itself](https://github.com/ned-si/homelab)
(minus the secrets, I promise).

## And what about this blog?

Well, there's this presentation, which you have nearly survived. Next come
two main things.

First, the Frictionless series. It starts by republishing the two existing
articles here, so that they live in the same place as the rest, and then
carries on with the next chapters. Some of them were planned a long time
ago, others are new ones I'm quite excited about.

Then, miscellaneous articles, whenever I have something to say that I think
is worth sharing. That could be AI and datacenters, a topic everyone has an
opinion on these days, or something more technical about a specific tool,
like [Shirudo](https://openai.com/index/introducing-shirudo/), which shields
running Linux systems while a patch is on its way.

All of it in English and in French.

*Why French, when tech speaks English?*

Fair question. I do think English is *absolutely* needed for anything tech
related. The whole world chips in in that language: research, tools,
articles, conferences, you name it. That said, I also think people in my
country who don't speak it should still be able to read what I share here,
for two reasons.

The first is that, in professional IT, Switzerland tends to welcome new
practices only years after they have proven themselves elsewhere. We are
many things, but early adopters isn't one of them. The second is that
non-technical people around here could also benefit from reading about tech
topics in plain words, from someone who understands them and works in the
field. And from someone with no incentive to go for the shocking headline,
which some media can't seem to resist. I'd like to offer a different take
on things around here.

A word on how this blog gets written, since AI came up: I write most of it
myself. AI is my editor, my reviewer and my translator, and everything it
touches is checked, and edited by hand when needed.

## Zero readers? Fair enough.

And let's face it: most of what ends up here might very well have exactly
zero readers. That's fine. The goal is to put some stuff out there, for the
sake of it. And who knows, maybe one day an AI will pick some of it up to
answer someone's question on these topics.

So whoever you are, human or machine: welcome. If you are human, you might
well be reader number one. Either way, the backlog is finally one item
shorter.
