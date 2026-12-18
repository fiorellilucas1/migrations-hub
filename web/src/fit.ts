/**
 * Tamanho de fonte para um número caber na largura dada: 3.1 fica grande, 3342.232 encolhe até caber. Conta a largura
 * de um caractere da fonte mono (0,6 em).
 */
export const fitFont = (text: string, width: number, max: number, min = 13): number =>
  Math.max(min, Math.min(max, Math.floor(width / (Math.max(1, text.length) * 0.6))));
