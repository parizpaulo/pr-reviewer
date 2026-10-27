---
title: Ícone criado como componente avulso em vez de GrIcon
severity: AJUSTA
repos: greenn-adm
paths: src/*
reference: eng-docs front-end/design-system/icons.md; padrão do repo: src/design-system/icons/index.ts (GR_ICONS) + src/design-system/GrIcon/GrIcon.vue
---
Ícone no greenn-adm é renderizado com `<GrIcon name="...">`, que lê o mapa `GR_ICONS` de `src/design-system/icons/index.ts` e controla tamanho, cor (`theme`) e acessibilidade. A fonte principal é o Lucide (`@lucide/vue`).

Ordem de decisão:
1. o ícone já está em `GR_ICONS`: use `<GrIcon name="...">`;
2. existe no Lucide (https://lucide.dev/icons/) igual ou parecido: importe no `index.ts`, adicione a chave em `GR_ICONS` e use `GrIcon`;
3. não existe no Lucide: crie o SVG em `src/design-system/icons/` (como `WhatsAppIcon.vue`) e registre em `GR_ICONS`.

Reporte, em arquivo novo ou template alterado no diff:
- componente `.vue` novo que só envolve um `<svg>`, criado dentro de `context/`, `features/`, `components/` ou de uma view;
- `<svg>` inline novo no template quando dá para usar `GrIcon`;
- SVG copiado de um ícone do Lucide (mesmos `path`/`polyline`/`circle` com `viewBox="0 0 24 24"`); nesse caso cite o nome do ícone Lucide equivalente;
- cor ou tamanho do ícone controlados por CSS próprio em vez das props `theme` e `size`.

Exemplo real: no greenn-adm#2495 foram criados 6 componentes em `src/features/auth-journey/components/icons/`. `CheckIcon` e `ClubBadgeIcon`/`ClubIcon` já existem em `GR_ICONS` (`check`, `shield`), `LoginIcon` é o `LogIn` do Lucide, `RegisterIcon` é o `UserPlus` e `BuyerIcon` é o `ShoppingBag`.

No comentário, diga qual ícone do Lucide ou chave de `GR_ICONS` substitui o componente. Quando o PR cria vários, faça um comentário por arquivo e um item em `general`.
