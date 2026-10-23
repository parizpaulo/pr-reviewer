
Regras do time (obrigatórias):
Estas regras vêm do revisor humano do time e cobrem o que ele reprovaria num review. Elas valem acima do `nao-reportar.md` e do contraditório: se o código novo ou alterado viola uma delas, reporte. Código antigo fora do diff ou pasta legada não é precedente para arquivo novo.
- Cada violação vira achado com a severidade da regra, `source` = `regras` e `rule` = o id entre colchetes.
- Agrupe: a mesma regra violada várias vezes no mesmo arquivo vira um comentário só, ancorado na primeira linha, citando as outras linhas no texto.
- Se outra skill achar o mesmo problema, fica um comentário só, com `source` = `regras` e o `rule`.
- Não invente violação: na dúvida, não reporte.

{rules}
