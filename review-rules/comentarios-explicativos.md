---
title: Comentário que explica o que o código faz
severity: AJUSTA
reference: https://github.com/greenn-company/greenn-adm/pull/2528
---
O código novo ou alterado não pode vir com comentários que explicam o que ele faz. O padrão do time é zero comentário novo: quem lê entende pelo nome da variável, da função ou do tipo.

Reporte, só em linhas adicionadas ou alteradas no diff:
- comentário que descreve o que a linha ou o bloco faz (`// busca o usuário`, `// valida o input`, `// monta o payload`);
- comentário redundante, que repete o nome da função ou da variável;
- comentário desatualizado, que não condiz mais com o código;
- código comentado;
- banner ou marcador de seção (`// --- helpers ---`, `// ===== ... =====`);
- narração passo a passo (`// 1. ...`, `// 2. ...`);
- JSDoc, TSDoc ou PHPDoc que só repete a assinatura (`@param name o nome`);
- TODO ou FIXME sem dono e sem ação.

Não reporte:
- docblock que acrescenta tipo que a linguagem não expressa (`@param array<int, User>`, `@return list<string>`, `@template`, `@throws`);
- comentário de porquê: regra de negócio, workaround, restrição externa, invariante ou link para issue;
- TODO ou FIXME com dono, ação ou issue;
- diretivas de ferramenta (`eslint-disable` com motivo, `@phpstan-ignore`, `prettier-ignore`, licença, shebang).

No comentário do PR, diga para tirar o comentário e, quando fizer sentido, qual nome ou extração deixa o código claro sem ele. Se aparecer em 3 ou mais lugares do PR, não comente linha por linha: faça um único item em `general` listando os `arquivo:linha`.
