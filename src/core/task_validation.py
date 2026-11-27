"""Validação segura de campos do arquivo e unicidade das definições."""
import re
from task_fields import normalize_task_id, parse_events, server_type_of


# Valida o campo de eventos (se informado). O formato depende do tipo da tarefa:
# esporádica (período < 0) usa instantes "0,5,12"; as demais usam uma lista de textos.
# Devolve True se estiver certo; senão acrescenta um aviso ao log e devolve False.
def validate_events_field(events_str, period, line_idx, log):
    try:
        parse_events(events_str, period)
    except ValueError as error:
        log.append(f"Warning: Line {line_idx} ignored. {error}")
        return False
    return True


# Verifica campos, identificadores e cores antes de aceitar uma definição.
# Os avisos e erros encontrados são acrescentados ao log (lista de textos).
def task_is_valid(task_line, i, log, seen_ids=None, seen_colors=None):
    line_idx = i + 1

    # 1. Checagem de quantidade de colunas
    if len(task_line) not in (6, 7):
        log.append(f"Warning: Line {line_idx} doesn't have the correct number of parameters. Invalid format.")
        return False

    # Remove espacos em branco das extremidades de todos os campos de uma so vez
    fields = [field.strip() for field in task_line]
    t_id_str, t_color, t_arr_str, t_dur_str, t_per_str, t_dl_str = fields[:6]

    # 2. Conversão e validação dos campos inteiros
    try:
        t_id = normalize_task_id(t_id_str)
    except ValueError as error:
        log.append(f"Warning: Line {line_idx} has an invalid task ID. {error}")
        return False
    try:
        t_arrival = int(t_arr_str)
        t_duration = int(t_dur_str)
        t_period = int(t_per_str)
        t_deadline = int(t_dl_str)
    except ValueError:
        log.append(f"Warning: Line {line_idx} has invalid numeric parameters. "
                   "All numeric parameters must be valid integers.")
        return False

    # Regras de limite: duration e deadline > 0; arrival >= 0.
    # O período pode ser > 0 (periódica), 0 (aperiódica) ou < 0 (esporádica).
    # Só a aperiódica pode ter deadline 0, que quer dizer "sem prazo" (seção 2.8.2).
    deadline_ok = t_deadline > 0 or (t_deadline == 0 and t_period == 0)
    if t_duration <= 0 or not deadline_ok or t_arrival < 0:
        log.append(f"Warning: Line {line_idx} has invalid numeric parameters. "
                   "duration and deadline must be > 0 (deadline 0 only for aperiodic tasks); "
                   "arrival must be >= 0.")
        return False

    # Servidores (BSxx, PSxx, DSxx, SSxx) são tarefas periódicas (item 2 do projeto B).
    if server_type_of(t_id) is not None and t_period <= 0:
        log.append(f"Warning: Line {line_idx} ignored. Server {t_id} must have period > 0.")
        return False

    # task_validation.py:58-61
    if seen_ids is not None:
        if t_id in seen_ids:
            log.append(f"Warning: Line {line_idx} ignored. Task ID {t_id} is duplicated.")
            return False
        seen_ids.add(t_id)

    # 3. Validação da cor em hexadecimal (6 caracteres)
    if not re.match(r'^[0-9a-fA-F]{6}$', t_color):
        log.append(f"Warning: Line {line_idx} ignored. Color '{t_color}' is not a valid hex format.")
        return False

    # Cada tarefa precisa de uma cor diferente.
    if seen_colors is not None:
        normalized_color = t_color.upper()
        if normalized_color in seen_colors:
            log.append(f"Error: Line {line_idx}: color {normalized_color} is already used by another task.")
            return False
        seen_colors.add(normalized_color)

    # 4. Validação do campo de eventos. A esporádica precisa listar as ocorrências.
    events_str = fields[6] if len(fields) == 7 else ""
    if events_str or t_period < 0:
        if not validate_events_field(events_str, t_period, line_idx, log):
            return False

    return True
