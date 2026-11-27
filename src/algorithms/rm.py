"""Rate Monotonic (RM): ganha a tarefa de menor período."""
# Cada arquivo .py desta pasta é um algoritmo de escalonamento. Para criar outro, copie este
# arquivo com outro nome, troque NAME e a função priority. O programa encontra o arquivo
# sozinho ao iniciar (ver load_algorithms em core/choose_task.py). Arquivos cujo nome começa
# com "_" são ignorados.
#
# O que o arquivo pode definir:
#   NAME                (obrigatório) abreviação usada no arquivo de configuração, ex.: "RM"
#   priority(task)      (obrigatório, a menos que haja select) "nota" da tarefa:
#                       menor nota = maior prioridade. Notas iguais vão para o desempate
#                       padrão (já executando, menor prazo, menor ingresso, menor duração, sorteio)
#   select(tasks, state, rng)   (opcional) escolhe a tarefa no lugar de priority
#   tick_event(state)           (opcional) chamada a cada tick; devolve True para reescalonar
#   edit_signature(task)        (opcional) dados de uma tarefa que, se editados, mudam a escolha
#   utilization_limit(n)        (opcional) limite de utilização para n tarefas em 1 CPU, usado
#                               no teste de escalonabilidade; sem ele, o teste sempre aprova
#
# Campos úteis da tarefa: period, deadline, arrival, duration, computational_time,
# absolute_deadline, rate_period (período para o RM, inclusive aperiódica/esporádica).

NAME = "RM"


# Menor período = maior prioridade (ver TCB.rate_period para aperiódicas e esporádicas).
def priority(task):
    return task.rate_period


# Limite de Liu e Layland: U <= n (2^(1/n) - 1) (equação [2] do capítulo).
def utilization_limit(n):
    if n == 0:
        return 1.0
    return n * (2 ** (1 / n) - 1)
