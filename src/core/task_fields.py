"""Conversão e validação dos campos editáveis de uma tarefa."""
import ast
from copy import deepcopy
import math
import re

# Campos de uma tarefa que o usuário pode alterar (o ID não muda nunca)
TASK_FIELDS = ("color", "arrival", "duration", "period", "deadline", "events")


# Confere e padroniza o identificador de uma tarefa: letras e números, sem espaços
# (ex.: "T1", "t30" ou "7"). Maiúsculas e minúsculas valem o mesmo, então vira maiúsculo.
# Identificador só de dígitos precisa ser maior que zero ("007" vira "7").
def normalize_task_id(value):
    text = str(value).strip().upper()
    if not re.fullmatch(r"[A-Z0-9]+", text):
        raise ValueError("Identificador inválido. Use letras e números, sem espaços (ex.: T1 ou 30).")
    if text.isdigit():
        if int(text) <= 0:
            raise ValueError("Identificador numérico deve ser maior que zero.")
        text = str(int(text))
    return text


# Tipos de tarefa, dados pelo campo "período" (item 1.2 e 1.3 do projeto B):
#   período > 0  periódica: é liberada a cada "período" ticks
#   período = 0  aperiódica: é liberada uma única vez, no ingresso
#   período < 0  esporádica: o valor absoluto é o intervalo mínimo entre duas ocorrências,
#                que são listadas no campo de eventos (instantes relativos ao ingresso)
# Limite de ocorrências de uma tarefa esporádica (orientação do professor). Todas as
# ocorrências vêm listadas no arquivo.
SPORADIC_LIMIT = 100

PERIODIC = "periodic"
APERIODIC = "aperiodic"
SPORADIC = "sporadic"


# Tipos de servidor (projeto B, item 2), indicados pelo prefixo do ID: BSxx, PSxx, DSxx ou SSxx
# ("xx" é um número inteiro que diferencia servidores do mesmo tipo).
BACKGROUND = "BS"
POLLING = "PS"
DEFERRABLE = "DS"
SPORADIC_SERVER = "SS"


# Devolve o tipo de servidor do ID (BACKGROUND, POLLING...) ou None se não for servidor.
def server_type_of(task_id):
    match = re.fullmatch(r"(BS|PS|DS|SS)[0-9]+", str(task_id).strip().upper())
    if match is None:
        return None
    return match.group(1)


# Diz o tipo de uma tarefa a partir do seu período.
def period_kind(period):
    if period > 0:
        return PERIODIC
    if period == 0:
        return APERIODIC
    return SPORADIC


# Prazo absoluto de uma instância. Uma aperiódica com prazo 0 não tem prazo (seção 2.8.2):
# o prazo absoluto vira "infinito", então ela nunca perde prazo, fica por último no EDF e
# é atendida pela ordem de chegada (FIFO) na fila do servidor.
def absolute_deadline_of(arrival, deadline):
    if deadline == 0:
        return math.inf
    return arrival + deadline


# Converte um texto em inteiro (de qualquer sinal) e informa o campo na mensagem de erro.
def to_integer(value, name):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{name} deve ser um número inteiro.") from None


# Converte o campo de eventos em uma lista de textos.
# Aceita o texto do arquivo/formulário ou uma lista já pronta. Para tarefa esporádica
# (período < 0) os eventos são os instantes "0,5,12" (ou a lista ['0', '5', '12']):
# devem ser inteiros >= 0 e a distância entre ocorrências consecutivas não pode ser menor
# que o período mínimo. Os instantes saem ordenados.
def parse_events(value, period):
    if isinstance(value, str):
        text = value.strip()
        if text == "":
            items = []
        elif period_kind(period) == SPORADIC and not text.startswith("["):
            items = [part.strip() for part in text.split(",")]
        else:
            try:
                items = ast.literal_eval(text)
            except (ValueError, SyntaxError):
                raise ValueError("Eventos devem ser uma lista de textos, por exemplo ['evento1'].") from None
    else:
        items = value
    if not isinstance(items, list) or any(not isinstance(item, str) for item in items):
        raise ValueError("Eventos devem ser uma lista de textos, por exemplo ['evento1'].")

    if period_kind(period) != SPORADIC:
        return list(items)

    message = "Os instantes de uma tarefa esporádica devem ser inteiros não negativos separados por vírgula (ex.: 0,5,12)."
    if len(items) == 0:
        raise ValueError(message)
    times = []
    for item in items:
        if not item.strip().isdigit():
            raise ValueError(message)
        times.append(int(item))
    if len(times) > SPORADIC_LIMIT:
        raise ValueError(f"Uma tarefa esporádica pode ter no máximo {SPORADIC_LIMIT} ocorrências "
                         f"(foram informadas {len(times)}).")
    times.sort()
    for before, after in zip(times, times[1:]):
        if after - before < -period:
            raise ValueError(f"Os instantes {before} e {after} estão mais próximos que o período mínimo {-period} da tarefa esporádica.")
    return [str(time) for time in times]


# Distância (em ticks) entre a chegada da instância "first" e a da instância "second",
# segundo os valores de uma tarefa: periódica soma o período; esporádica usa os instantes
# listados; aperiódica só tem uma instância.
def release_gap(values, first, second):
    kind = period_kind(values["period"])
    if kind == PERIODIC:
        return (second - first) * values["period"]
    if kind == SPORADIC:
        return int(values["events"][second - 1]) - int(values["events"][first - 1])
    return 0


# Converte um campo numérico
def positive_integer(value, name, minimum=1):
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{name} deve ser um número inteiro.") from None
    if number < minimum:
        raise ValueError(f"{name} deve ser maior ou igual a {minimum}.")
    return number


# Normaliza atributos de tarefas.
# Devolve um dicionário com todos os campos de TASK_FIELDS: os valores de "changes"
# onde existirem e os valores atuais da tarefa nos demais. Levanta ValueError se algo for inválido.
# Tarefa nova (is_new) pode ter qualquer tipo; para uma tarefa existente o tipo não muda.
def validate_changes(task, changes, is_new=False):
    if any(key not in TASK_FIELDS for key in changes):
        raise ValueError("A edição contém um campo de tarefa desconhecido.")
    values = {key: deepcopy(changes.get(key, getattr(task, key))) for key in TASK_FIELDS}

    values["color"] = str(values["color"]).strip().removeprefix("#").upper()
    if not re.fullmatch(r"[0-9A-F]{6}", values["color"]):
        raise ValueError("Cor inválida. Use seis dígitos RGB hexadecimais, por exemplo FF0000.")

    values["period"] = to_integer(values["period"], "Período")
    # Só a aperiódica pode ter prazo 0 (= sem prazo); as outras precisam de prazo >= 1.
    for key, label in (("arrival", "Ingresso"), ("duration", "Duração"), ("deadline", "Prazo")):
        minimum = 1
        if key == "arrival" or (key == "deadline" and period_kind(values["period"]) == APERIODIC):
            minimum = 0
        values[key] = positive_integer(values[key], label, minimum)

    if not is_new and period_kind(values["period"]) != period_kind(task.period):
        raise ValueError("O tipo da tarefa (periódica, aperiódica ou esporádica) não muda durante a simulação: "
                         "o sinal do período precisa ser mantido. Remova a tarefa e inclua outra.")
    values["events"] = parse_events(values["events"], values["period"])
    if not is_new and period_kind(task.period) == SPORADIC and values["events"] != task.events:
        raise ValueError("Os instantes das ocorrências de uma tarefa esporádica não mudam durante a simulação. "
                         "Remova a tarefa e inclua outra.")
    return values
