"""Teste de escalonabilidade (projeto B, item 3), feito antes de aceitar uma tarefa no sistema."""
# O teste usa a utilização do processador (seção 2.4 do capítulo):
#   RM   U <= n (2^(1/n) - 1)      (condição suficiente; n = tarefas que contam)
#   EDF  U <= 1                    (necessária e suficiente quando prazo = período)
# Com m processadores, o limite é multiplicado por m (U <= m x limite). Essa extensão é uma
# decisão nossa: o capítulo só traz testes para 1 processador.
#
# O que conta na utilização U (carga de cada definição de tarefa):
#   periódica          C / min(P, D)  (com prazo menor que o período, usa o prazo: mais seguro)
#   servidor PS/DS/SS  C / P          (o servidor ocupa no máximo C a cada P; seção 2.8.1)
#   servidor BS        0              (só usa CPU que sobrou, não atrasa ninguém)
#   aperiódica         0              (executa uma vez só: não tem taxa de chegada)
#   esporádica         0 com servidor (executa dentro da capacidade dele, que já conta);
#                      sem servidor no sistema, concorre direto: C / min(|P|, D)
#
# Com Deferrable Server no RM, vale também a condição da equação [19] do capítulo:
#   Up <= ln((Uds + 2) / (2 Uds + 1)), com Up e Uds divididos por m.
#
# Um algoritmo sem teste conhecido (incluído no registro de choose_task.py) é sempre aprovado.
import math

from task_fields import server_type_of, period_kind, PERIODIC, SPORADIC, BACKGROUND, DEFERRABLE

# Folga para comparar números com vírgula (ex.: 0.1 + 0.2 não é exatamente 0.3)
EPSILON = 1e-9


# Carga (utilização) de uma definição de tarefa. "task" só precisa ter id, duration, period
# e deadline (serve um TCB ou um TaskInfo).
def load_of(task, with_servers=True):
    if period_kind(task.period) == SPORADIC and not with_servers:
        return task.duration / min(-task.period, task.deadline)
    if period_kind(task.period) != PERIODIC:
        return 0.0
    kind = server_type_of(task.id)
    if kind == BACKGROUND:
        return 0.0
    if kind is not None:
        return task.duration / task.period
    return task.duration / min(task.period, task.deadline)


# Limite de utilização do RM para n tarefas em 1 processador (equação [2] do capítulo).
def rm_bound(n):
    if n == 0:
        return 1.0
    return n * (2 ** (1 / n) - 1)


# Resultado de um teste (como uma struct em C).
#   ok      aprovado ou não
#   total   utilização U somada
#   limit   limite usado (já multiplicado pelo número de CPUs)
#   text    explicação com os números, para o log e as mensagens
class TestResult:
    def __init__(self, ok, total, limit, text):
        self.ok = ok
        self.total = total
        self.limit = limit
        self.text = text


# Testa um conjunto de definições de tarefas com o algoritmo e a quantidade de CPUs dados.
# with_servers diz se há servidor no sistema (se None, olha o próprio conjunto).
def check(tasks, algorithm, num_cpus, with_servers=None):
    if with_servers is None:
        with_servers = any(server_type_of(task.id) is not None for task in tasks)
    counted = [task for task in tasks if load_of(task, with_servers) > 0]
    total = sum(load_of(task, with_servers) for task in counted)

    if algorithm == "RM":
        one_cpu = rm_bound(len(counted))
        rule = f"RM, n={len(counted)}"
    elif algorithm == "EDF":
        one_cpu = 1.0
        rule = "EDF"
    else:
        return TestResult(True, total, float("inf"), f"no known test for {algorithm}: accepted")

    limit = num_cpus * one_cpu
    ok = total <= limit + EPSILON
    text = f"{rule}: U = {total:.3f} {'<=' if ok else '>'} {num_cpus} x {one_cpu:.3f} = {limit:.3f}"

    deferrable = [task for task in counted if server_type_of(task.id) == DEFERRABLE]
    if algorithm == "RM" and len(deferrable) > 0:
        u_ds = sum(load_of(task) for task in deferrable) / num_cpus
        u_p = total / num_cpus - u_ds
        ds_limit = math.log((u_ds + 2) / (2 * u_ds + 1))
        ds_ok = u_p <= ds_limit + EPSILON
        text += f"; with DS: Up = {u_p:.3f} {'<=' if ds_ok else '>'} ln((Uds+2)/(2Uds+1)) = {ds_limit:.3f}"
        ok = ok and ds_ok
    return TestResult(ok, total, limit, text)


# Admissão das tarefas do arquivo, na ordem em que aparecem: cada uma só entra se o sistema
# com ela passar no teste. Se "reject" for falso, a tarefa reprovada entra mesmo assim (com
# aviso). Devolve (tarefas aceitas, mensagens das recusadas). Tudo vai para o log.
def admit_tasks(tasks, algorithm, num_cpus, log, reject):
    log.append("=== SCHEDULABILITY TEST ===")
    accepted = []
    rejected = []
    with_servers = any(server_type_of(task.id) is not None for task in tasks)
    for task in tasks:
        if load_of(task, with_servers) == 0:
            accepted.append(task)
            log.append(f"Task {task.id}: accepted (no processor load of its own).")
            continue
        result = check(accepted + [task], algorithm, num_cpus, with_servers)
        if result.ok:
            accepted.append(task)
            log.append(f"Task {task.id}: accepted ({result.text}).")
        elif reject:
            rejected.append(f"Tarefa {task.id} recusada: {result.text}")
            log.append(f"Warning: Task {task.id} rejected by the schedulability test ({result.text}).")
        else:
            accepted.append(task)
            log.append(f"Warning: Task {task.id} fails the schedulability test ({result.text}) "
                       "but was accepted (rejection disabled).")
    return accepted, rejected


# Definições de tarefas que ainda estão no sistema: não removidas e com alguma instância ativa
# (uma periódica que já completou suas instâncias não ocupa mais o processador).
def system_tasks(state):
    tasks = []
    for info in state.result.tasks:
        if info.removed_tick is None and len(state.active_instances(info.id)) > 0:
            tasks.append(info)
    return tasks


# Testa o sistema de um estado da simulação.
def check_state(state):
    return check(system_tasks(state), state.algorithm, len(state.processors_list))
