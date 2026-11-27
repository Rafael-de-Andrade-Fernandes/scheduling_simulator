"""Earliest Deadline First (EDF): ganha a tarefa com o prazo absoluto mais próximo."""
# Veja rm.py para a lista do que um arquivo de algoritmo pode definir.

NAME = "EDF"


# Prazo absoluto mais próximo = maior prioridade.
def priority(task):
    return task.absolute_deadline


# U <= 1 (necessária e suficiente quando prazo = período).
def utilization_limit(n):
    return 1.0
