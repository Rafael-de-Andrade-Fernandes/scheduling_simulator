"""Primitivas do Gantt completo, com faixas para instâncias simultâneas."""
# Gera o gráfico de Gantt como formas primitivas (independente de biblioteca).
# Consome os dados de 'result' apenas em modo leitura.
from collections import defaultdict
import re
import textwrap

# Layout (pixels)
CELL_W = 34         # Largura por tick
ROW_H = 54          # Altura por tarefa
CPU_ROW_H = 30      # Altura por CPU
LEFT = 100          # Margem esquerda (rótulos)
TOP = 50            # Margem superior (título)
RIGHT = 30          # Margem direita
MIN_WIDTH = 820     # Inclui a legenda completa mesmo em simulações curtas
TASK_LABEL_SIZE = 13

# Offsets verticais da barra de execução (relativos a ROW_H)
BAR_TOP = 18        # Topo da barra (0..BAR_TOP: término / deadline miss / orçamento)
BAR_BOTTOM = 38     # Base da barra (BAR_BOTTOM..ROW_H: chegada / sorteio)

# Cores
COLOR_ARRIVAL = "#1565c0"
COLOR_FINISH = "#2e7d32"
COLOR_BUDGET_REPLENISHED = "#b8860b"
COLOR_BUDGET_EXHAUSTED = "#000000"
COLOR_BUDGET_DISCARDED = "#d32f2f"
COLOR_MISS = "#d32f2f"
COLOR_DRAW = "#f9a825"
COLOR_OFF = "#d0d0d0"
COLOR_GRID = "#e3e3e3"
COLOR_AXIS = "#000000"
COLOR_TEXT = "#000000"
COLOR_SUSPENDED = "#000000"
COLOR_SYSTEM = "#7b1fa2"
BUDGET_EVENT_COLORS = {
    "budget_replenished": COLOR_BUDGET_REPLENISHED,
    "budget_exhausted": COLOR_BUDGET_EXHAUSTED,
    "budget_discarded": COLOR_BUDGET_DISCARDED,
}
BUDGET_ARROW_SPACING = 10

# Projeto B, item 4: servidor e aperiódica/esporádica com desenhos diferentes da barra sólida.
#   servidor executando           hachurado (listras diagonais na cor do servidor)
#   aperiódica/esporádica         cor sólida com borda grossa
HATCH_STEP = 6        # Distância entre as listras do hachurado
HATCH_WIDTH = 2       # Espessura das listras
THICK_BORDER = 3      # Espessura da borda da aperiódica/esporádica
CPU_ABSENT = "absent"
LANE_H = ROW_H


# Chave de ordenação "natural" dos IDs: T2 vem antes de T10 (compara o número, não o texto).
# Cada pedaço vira uma tupla: números (0, valor, "") e letras (1, 0, texto), que se comparam entre si.
def id_sort_key(task_id):
    key = []
    for part in re.split(r"(\d+)", task_id):
        if part.isdigit():
            key.append((0, int(part), ""))
        elif part != "":
            key.append((1, 0, part))
    return key


# Linha de uma tarefa no gráfico. Se duas instâncias executam ao mesmo tempo, cada uma
# ganha uma faixa própria dentro da linha (para uma não esconder a outra).
#   top     posição y do topo da linha
#   height  altura da linha (cresce com o número de faixas)
#   lanes   número da instância -> número da faixa (0, 1, 2...)
class TaskRow:
    def __init__(self, top, height, lanes):
        self.top = top
        self.height = height
        self.lanes = lanes

    # Resolve a posição vertical da instância na sua faixa, sem sobrepor outras.
    def instance_y(self, instance):
        return self.top + self.lanes.get(instance, 0) * LANE_H


# Descobre o intervalo de ticks em que cada instância esteve ativa.
# Devolve um dicionário (id_da_tarefa, instância) -> [início, fim].
def find_instance_spans(result):
    spans = {}
    for event in result.events:
        if event.instance <= 0:
            continue
        key = (event.task_id, event.instance)
        if event.kind == 'arrival':
            # enquanto não terminar, a instância fica ativa até o fim da simulação
            spans.setdefault(key, [event.tick, result.total_ticks])
        elif event.kind == 'finish':
            span = spans.setdefault(key, [event.tick, event.tick])
            span[1] = max(event.tick - 1, span[0])
    return spans


# Distribui as instâncias de uma tarefa em faixas: uma instância só reaproveita a faixa
# de outra depois que a outra terminou. Devolve (instância -> faixa, quantidade de faixas).
def assign_lanes(spans, task_id):
    jobs = []
    for (index, instance), (start, end) in spans.items():
        if index == task_id:
            jobs.append((start, end, instance))
    jobs.sort()

    lanes = {}
    lane_ends = []      # lane_ends[i] = último tick ocupado na faixa i
    for start, end, instance in jobs:
        lane = len(lane_ends)
        for i in range(len(lane_ends)):
            if lane_ends[i] < start:
                lane = i
                break
        if lane == len(lane_ends):
            lane_ends.append(end)
        else:
            lane_ends[lane] = end
        lanes[instance] = lane
    return lanes, len(lane_ends)


# Maior número de CPUs que o servidor usou ao mesmo tempo (cada uma vira uma faixa da linha dele).
def server_lane_count(result, task_id):
    most = 1
    for row in result.server_timeline:
        count = sum(1 for server in row if server is not None and server[0] == task_id)
        most = max(most, count)
    return most


# Calcula a linha (TaskRow) de cada tarefa, com IDs decrescentes de cima para baixo.
# A linha de um servidor tem uma faixa para cada CPU que ele usou ao mesmo tempo.
def build_rows(result):
    spans = find_instance_spans(result)
    rows = {}
    offset = TOP
    server_ids = [info.id for info in result.tasks if info.server_type is not None]
    for task_id in sorted((info.id for info in result.tasks), key=id_sort_key, reverse=True):
        lanes, lane_count = assign_lanes(spans, task_id)
        if task_id in server_ids:
            lane_count = server_lane_count(result, task_id)
        height = ROW_H + max(0, lane_count - 1) * LANE_H
        rows[task_id] = TaskRow(offset, height, lanes)
        offset += height
    return rows


# Uma forma desenhável. O campo "kind" diz quais
# outros campos valem:
#   "rect"    -> x1, y1, x2, y2, fill, outline
#   "line"    -> x1, y1, x2, y2, outline (cor), width
#   "polygon" -> points (lista de pares (x, y)), fill, outline
#   "text"    -> x1, y1 (posição), text, size, anchor ("start", "middle" ou "end"), fill (cor)
# task_id: se for maior que 0, a forma pertence a essa tarefa (o clique nela seleciona a tarefa).
# is_background: marca o retângulo de fundo da linha da tarefa (usado para destacar a seleção).
class Shape:
    def __init__(self, kind):
        self.kind = kind
        self.x1 = 0
        self.y1 = 0
        self.x2 = 0
        self.y2 = 0
        self.points = []
        self.fill = ""
        self.outline = ""
        self.width = 1
        self.text = ""
        self.size = 11
        self.anchor = "start"
        self.task_id = ""   # "" = a forma não pertence a nenhuma tarefa
        self.is_background = False
        self.pattern = ""   # "dots" = pontos pretos sobre o fundo


# Acrescenta uma área com cor/padrão e etiquetas de seleção da tarefa.
# width é a espessura da borda.
def add_rect(shapes, x1, y1, x2, y2, fill, outline, task_id="", is_background=False, pattern="", width=1):
    s = Shape("rect")
    s.x1, s.y1, s.x2, s.y2 = x1, y1, x2, y2
    s.fill = fill
    s.outline = outline
    s.task_id = task_id
    s.is_background = is_background
    s.pattern = pattern
    s.width = width
    shapes.append(s)


# Acrescenta uma linha para grades, eixos, setas e símbolos de eventos.
def add_line(shapes, x1, y1, x2, y2, color, width=1, task_id=""):
    s = Shape("line")
    s.x1, s.y1, s.x2, s.y2 = x1, y1, x2, y2
    s.outline = color
    s.width = width
    s.task_id = task_id
    shapes.append(s)


# Retângulo hachurado: fundo branco, borda e listras diagonais (/) na cor dada.
# As listras são linhas comuns cortadas nas bordas do retângulo, então o desenho é o
# mesmo na janela e no SVG.
def add_hatched_rect(shapes, x1, y1, x2, y2, color, task_id=""):
    add_rect(shapes, x1, y1, x2, y2, "#ffffff", color, task_id)
    height = y2 - y1
    # Cada listra sai de (x1 + k, y2) e sobe a 45 graus até (x1 + k + height, y1).
    k = -height
    while k < x2 - x1:
        start_x = max(x1, x1 + k)
        end_x = min(x2, x1 + k + height)
        if start_x < end_x:
            add_line(shapes, start_x, y2 - (start_x - x1 - k), end_x, y2 - (end_x - x1 - k),
                     color, HATCH_WIDTH, task_id)
        k += HATCH_STEP


# Acrescenta um polígono independente do renderizador.
def add_polygon(shapes, points, fill, outline):
    s = Shape("polygon")
    s.points = points
    s.fill = fill
    s.outline = outline
    shapes.append(s)


# Acrescenta texto com âncora e identificação opcional da tarefa.
def add_text(shapes, x, y, text, size=11, anchor="start", color=COLOR_TEXT, task_id=""):
    s = Shape("text")
    s.x1, s.y1 = x, y
    s.text = text
    s.size = size
    s.anchor = anchor
    s.fill = color
    s.task_id = task_id
    shapes.append(s)


# ---------- Símbolos dos eventos ----------

# Seta para cima: a ponta fica em y_tip e a base em y_base (y_base > y_tip)
def add_arrow_up(shapes, x, y_base, y_tip, color):
    add_line(shapes, x, y_base, x, y_tip + 4, color, 2)
    add_polygon(shapes, [(x, y_tip), (x - 4, y_tip + 7), (x + 4, y_tip + 7)], color, color)


# Seta para baixo: a ponta fica em y_tip e a base em y_base (y_base < y_tip)
def add_arrow_down(shapes, x, y_base, y_tip, color):
    add_line(shapes, x, y_base, x, y_tip - 4, color, 2)
    add_polygon(shapes, [(x, y_tip), (x - 4, y_tip - 7), (x + 4, y_tip - 7)], color, color)


# X vermelho centrado em (x, y)
def add_cross(shapes, x, y, color):
    add_line(shapes, x - 5, y - 5, x + 5, y + 5, color, 2)
    add_line(shapes, x - 5, y + 5, x + 5, y - 5, color, 2)


# Losango centrado em (x, y)
def add_diamond(shapes, x, y, color):
    add_polygon(shapes, [(x, y - 6), (x + 6, y), (x, y + 6), (x - 6, y)], color, "#000000")


# ---------- Funções auxiliares ----------

# "00FF00" -> "#00FF00"
def to_css_color(hex_color):
    return "#" + hex_color


# Escolhe texto preto ou branco, o que ficar mais legível sobre a cor de fundo
def text_color_for(hex_color):
    red = int(hex_color[0:2], 16)
    green = int(hex_color[2:4], 16)
    blue = int(hex_color[4:6], 16)
    brightness = 0.299 * red + 0.587 * green + 0.114 * blue
    if brightness > 150:
        return "#000000"
    return "#ffffff"


# Posição horizontal (em pixels) do início de um tick
def tick_x(tick):
    return LEFT + tick * CELL_W


# Distingue CPU desligada de CPU que ainda não existia naquele intervalo.
def cpu_at(result, tick, cpu):
    row = result.timeline[tick]
    return row[cpu] if cpu < len(row) else CPU_ABSENT


# ---------- Montagem do gráfico ----------

# Fundo branco de cada linha de tarefa. Serve para o clique "pegar" em qualquer
# ponto da linha e para destacar a tarefa selecionada.
def build_row_backgrounds(shapes, result, rows_by_id):
    for task_id in rows_by_id:
        row = rows_by_id[task_id]
        add_rect(shapes, LEFT, row.top, tick_x(result.total_ticks), row.top + row.height,
                 "#ffffff", "#ffffff", task_id, True)


# Desenha a grade, os rótulos T1, T2... e as barras de execução de cada tarefa
def build_task_rows(shapes, result, rows_by_id, info_by_id):
    for task_id in rows_by_id:
        row = rows_by_id[task_id]
        add_line(shapes, LEFT, row.top + row.height, tick_x(result.total_ticks), row.top + row.height, COLOR_GRID)
        add_text(shapes, LEFT - 10, row.top + row.height / 2, info_by_id[task_id].display_id,
                 TASK_LABEL_SIZE, "end", COLOR_TEXT, task_id)

    # Barras: para cada tick e cada CPU, pinta a célula da tarefa que executou.
    # Quando a CPU estava com um servidor, a aperiódica atendida aparece na linha dela
    # e o servidor também aparece na linha dele (server_timeline), hachurado.
    for tick in range(result.total_ticks):
        for cpu, running in enumerate(result.timeline[tick]):
            if running is not None:
                add_run_cell(shapes, rows_by_id, info_by_id, tick, cpu, running)
        # Um servidor em várias CPUs no mesmo tick ocupa uma faixa por CPU.
        lane_by_server = {}
        for cpu, server in enumerate(result.server_timeline[tick]):
            if server is not None:
                lane = lane_by_server.get(server[0], 0)
                lane_by_server[server[0]] = lane + 1
                add_server_cell(shapes, rows_by_id, info_by_id, tick, server, result.timeline[tick][cpu], lane)


# Pinta uma célula de execução (tarefa, instância) no tick e na CPU indicados.
# Aperiódica/esporádica: borda grossa; periódica: borda fina.
def add_run_cell(shapes, rows_by_id, info_by_id, tick, cpu, running):
    task_id = running[0]
    row = rows_by_id[task_id]
    row_y = row.instance_y(running[1])
    x = tick_x(tick)
    info = info_by_id[task_id]
    hex_color = info.color
    border = 1 if info.kind == "periodic" else THICK_BORDER
    add_rect(shapes, x, row_y + BAR_TOP, x + CELL_W, row_y + BAR_BOTTOM,
             to_css_color(hex_color), "#000000", task_id, width=border)
    label = f"P{cpu + 1}/I{running[1]}" if row.height > ROW_H else f"P{cpu + 1}"
    add_text(shapes, x + CELL_W / 2, row_y + (BAR_TOP + BAR_BOTTOM) / 2,
             label, 8 if row.height > ROW_H else 11, "middle", text_color_for(hex_color), task_id)


# Pinta uma célula do servidor (na faixa "lane"): hachurado na cor dele, com o nome da
# aperiódica atendida.
def add_server_cell(shapes, rows_by_id, info_by_id, tick, server, job, lane):
    task_id = server[0]
    row_y = rows_by_id[task_id].top + lane * LANE_H
    x = tick_x(tick)
    add_hatched_rect(shapes, x, row_y + BAR_TOP, x + CELL_W, row_y + BAR_BOTTOM,
                     to_css_color(info_by_id[task_id].color), task_id)
    if job is not None:
        # fundo branco só do tamanho do texto (cerca de 5,5 px por letra), para ler sobre as listras
        label = info_by_id[job[0]].display_id
        middle = row_y + (BAR_TOP + BAR_BOTTOM) / 2
        half = min(CELL_W / 2 - 2, len(label) * 2.75 + 2)
        add_rect(shapes, x + CELL_W / 2 - half, middle - 5, x + CELL_W / 2 + half, middle + 5,
                 "#ffffff", "#ffffff", task_id)
        add_text(shapes, x + CELL_W / 2, middle, label, 9, "middle", COLOR_TEXT, task_id)


# Desenha suspensão pontilhada e um marcador do estado atual no limite do relógio.
def build_suspended_rows(shapes, result, rows_by_id):
    for tick, suspended in enumerate(result.suspended_timeline):
        for task_id, instance in suspended:
            row_y = rows_by_id[task_id].instance_y(instance)
            add_rect(shapes, tick_x(tick), row_y + BAR_TOP, tick_x(tick + 1), row_y + BAR_BOTTOM,
                     COLOR_SUSPENDED, COLOR_SUSPENDED, task_id, pattern="dots")
    # Marcador no limite do relógio: indica a suspensão atual sem inventar um
    # intervalo de execução futuro antes que o usuário avance o próximo passo.
    for task_id, instance in result.current_suspended:
        row_y = rows_by_id[task_id].instance_y(instance)
        x = tick_x(result.total_ticks) + 5
        add_rect(shapes, x, row_y + BAR_TOP, x + 12, row_y + BAR_BOTTOM,
                 COLOR_SUSPENDED, COLOR_SUSPENDED, task_id, pattern="dots")


# Desenha as setas, X e losangos dos eventos
def build_events(shapes, result, rows_by_id):
    budget_events = defaultdict(dict)
    for event in result.events:
        if event.kind in BUDGET_EVENT_COLORS:
            # As chaves preservam a ordem de registro e evitam duas setas iguais no mesmo tick.
            budget_events[event.task_id, event.tick][event.kind] = None
            continue

        row = rows_by_id[event.task_id]
        row_y = row.instance_y(event.instance)
        x = tick_x(event.tick)

        if event.kind == "arrival":
            add_arrow_up(shapes, x, row_y + ROW_H - 1, row_y + BAR_BOTTOM, COLOR_ARRIVAL)
        elif event.kind == "finish":
            add_arrow_down(shapes, x, row_y + 1, row_y + BAR_TOP, COLOR_FINISH)
        elif event.kind == "deadline_miss":
            add_cross(shapes, x, row_y + BAR_TOP / 2, COLOR_MISS)
        elif event.kind == "draw":
            # o sorteio vale para o tick inteiro: o losango fica no meio da célula
            add_diamond(shapes, x + CELL_W / 2, row_y + BAR_BOTTOM + (ROW_H - BAR_BOTTOM) / 2, COLOR_DRAW)
        elif event.kind == 'remove':
            add_cross(shapes, x, row.top + row.height / 2, '#000000')

    # Os eventos de orçamento valem para todo o servidor, mesmo quando há várias faixas de CPU.
    for (task_id, tick), kinds in budget_events.items():
        row_y = rows_by_id[task_id].top
        x = tick_x(tick) - (len(kinds) - 1) * BUDGET_ARROW_SPACING // 2
        for kind in kinds:
            add_arrow_down(shapes, x, row_y + 1, row_y + BAR_TOP, BUDGET_EVENT_COLORS[kind])
            x += BUDGET_ARROW_SPACING


# Eixo X com o número de cada tick
def build_axis(shapes, result, axis_y):
    add_line(shapes, LEFT, axis_y, tick_x(result.total_ticks), axis_y, COLOR_AXIS, 2)
    for tick in range(result.total_ticks + 1):
        x = tick_x(tick)
        add_line(shapes, x, axis_y, x, axis_y + 5, COLOR_AXIS)
        add_text(shapes, x, axis_y + 17, str(tick), 11, "middle")
    add_text(shapes, tick_x(result.total_ticks) + 20, axis_y + 17, "tempo (ticks)", 11, "start")


# Servidor que ocupava a CPU no tick (ou None).
def server_at(result, tick, cpu):
    row = result.server_timeline[tick]
    return row[cpu] if cpu < len(row) else None


# Uma linha por processador. Períodos seguidos na mesma situação viram um retângulo só.
# Processador sem tarefa aparece em cinza com o texto OFF (processador desligado).
# CPU com servidor: metade de cima hachurada (servidor), metade de baixo na cor da
# aperiódica atendida, com borda grossa.
def build_cpu_rows(shapes, result, cpu_top, info_by_id):
    add_text(shapes, LEFT - 10, cpu_top - 10, "Processadores", 12, "end")

    for cpu in range(result.max_cpus):
        row_y = cpu_top + cpu * CPU_ROW_H
        add_text(shapes, LEFT - 10, row_y + CPU_ROW_H / 2, f"CPU {cpu + 1}", 12, "end")

        start = 0
        while start < result.total_ticks:
            current = cpu_at(result, start, cpu)
            server = server_at(result, start, cpu)
            # avança "end" enquanto a CPU continua fazendo a mesma coisa
            end = start + 1
            while (end < result.total_ticks and cpu_at(result, end, cpu) == current
                   and server_at(result, end, cpu) == server):
                end = end + 1

            x1 = tick_x(start)
            x2 = tick_x(end)
            if current == CPU_ABSENT:
                add_rect(shapes, x1, row_y + 3, x2, row_y + CPU_ROW_H - 3, "#ffffff", COLOR_GRID)
                add_text(shapes, (x1 + x2) / 2, row_y + CPU_ROW_H / 2, "-", 10, "middle", "#808080")
            elif current is None:
                add_rect(shapes, x1, row_y + 3, x2, row_y + CPU_ROW_H - 3, COLOR_OFF, "#808080")
                add_text(shapes, (x1 + x2) / 2, row_y + CPU_ROW_H / 2, "OFF", 10, "middle")
            elif server is not None:
                middle = row_y + CPU_ROW_H / 2
                add_hatched_rect(shapes, x1, row_y + 3, x2, middle,
                                 to_css_color(info_by_id[server[0]].color), server[0])
                task_id = current[0]
                info = info_by_id[task_id]
                hex_color = info.color
                add_rect(shapes, x1, middle, x2, row_y + CPU_ROW_H - 3, to_css_color(hex_color), "#000000",
                         task_id, width=THICK_BORDER)
                add_text(shapes, (x1 + x2) / 2, (middle + row_y + CPU_ROW_H - 3) / 2,
                         f"{info.display_id}({current[1]})", 8, "middle", text_color_for(hex_color), task_id)
            else:
                task_id = current[0]
                info = info_by_id[task_id]
                hex_color = info.color
                border = 1 if info.kind == "periodic" else THICK_BORDER
                add_rect(shapes, x1, row_y + 3, x2, row_y + CPU_ROW_H - 3, to_css_color(hex_color), "#000000",
                         task_id, width=border)
                add_text(shapes, (x1 + x2) / 2, row_y + CPU_ROW_H / 2, f"{info.display_id}({current[1]})",
                         10, "middle", text_color_for(hex_color), task_id)
            start = end


# Desenhos de exemplo da legenda. Todos recebem o centro (x, y) do exemplo.
def sample_running(shapes, x, y):
    add_rect(shapes, x - 14, y - 9, x + 14, y + 9, "#4e79a7", "#000000")
    add_text(shapes, x, y, "P1", 11, "middle", "#ffffff")


def sample_server(shapes, x, y):
    add_hatched_rect(shapes, x - 14, y - 9, x + 14, y + 9, "#4e79a7")
    add_rect(shapes, x - 8, y - 5, x + 8, y + 5, "#ffffff", "#ffffff")
    add_text(shapes, x, y, "A1", 9, "middle")


def sample_aperiodic(shapes, x, y):
    add_rect(shapes, x - 14, y - 9, x + 14, y + 9, "#f28e2b", "#000000", width=THICK_BORDER)
    add_text(shapes, x, y, "P1", 11, "middle")


def sample_cpu_server(shapes, x, y):
    add_hatched_rect(shapes, x - 14, y - 9, x + 14, y, "#4e79a7")
    add_rect(shapes, x - 14, y, x + 14, y + 9, "#f28e2b", "#000000", width=THICK_BORDER)


def sample_ready(shapes, x, y):
    add_rect(shapes, x - 14, y - 9, x + 14, y + 9, "#ffffff", COLOR_GRID)


def sample_suspended(shapes, x, y):
    add_rect(shapes, x - 14, y - 9, x + 14, y + 9, COLOR_SUSPENDED, COLOR_SUSPENDED, pattern="dots")


def sample_arrival(shapes, x, y):
    add_arrow_up(shapes, x, y + 10, y - 10, COLOR_ARRIVAL)


def sample_finish(shapes, x, y):
    add_arrow_down(shapes, x, y - 10, y + 10, COLOR_FINISH)


def sample_budget_replenished(shapes, x, y):
    add_arrow_down(shapes, x, y - 10, y + 10, COLOR_BUDGET_REPLENISHED)


def sample_budget_exhausted(shapes, x, y):
    add_arrow_down(shapes, x, y - 10, y + 10, COLOR_BUDGET_EXHAUSTED)


def sample_budget_discarded(shapes, x, y):
    add_arrow_down(shapes, x, y - 10, y + 10, COLOR_BUDGET_DISCARDED)


def sample_miss(shapes, x, y):
    add_cross(shapes, x, y, COLOR_MISS)


def sample_draw(shapes, x, y):
    add_diamond(shapes, x, y, COLOR_DRAW)


def sample_off(shapes, x, y):
    add_rect(shapes, x - 14, y - 9, x + 14, y + 9, COLOR_OFF, "#808080")
    add_text(shapes, x, y, "OFF", 10, "middle")


def sample_absent(shapes, x, y):
    add_rect(shapes, x - 14, y - 9, x + 14, y + 9, "#ffffff", COLOR_GRID)
    add_text(shapes, x, y, "-", 10, "middle", "#808080")


def sample_system(shapes, x, y):
    add_diamond(shapes, x, y, COLOR_SYSTEM)


def sample_removed(shapes, x, y):
    add_cross(shapes, x, y, '#000000')


# Tabela da legenda: (função que desenha o exemplo, texto explicativo).
# Para incluir um item novo, basta acrescentar uma linha.
LEGEND_ITEMS = [
    (sample_running, "Tarefa executando (cor da tarefa; P# indica o processador usado)"),
    (sample_server, "Servidor executando (hachurado; texto = aperiódica atendida; uma faixa por CPU em uso)"),
    (sample_aperiodic, "Aperiódica/esporádica executando (borda grossa), pelo servidor ou direto"),
    (sample_cpu_server, "CPU com servidor: em cima o servidor, embaixo a aperiódica atendida"),
    (sample_ready, "Tarefa na fila de prontos (sem cor)"),
    (sample_suspended, "Tarefa suspensa (preto pontilhado; marcador à direita = estado atual)"),
    (sample_arrival, "Chegada de uma instância da tarefa"),
    (sample_finish, "Término da execução da instância"),
    (sample_budget_replenished, "Renovação do orçamento do servidor"),
    (sample_budget_exhausted, "Esgotamento do orçamento do servidor"),
    (sample_budget_discarded, "Descarte de saldo por fila vazia"),
    (sample_miss, "Perda de prazo (deadline)"),
    (sample_draw, "Sorteio no desempate (a tarefa escolhida começa a executar)"),
    (sample_off, "Processador desligado (não há tarefa para executar)"),
    (sample_absent, "Processador inexistente nesse intervalo (quantidade alterada)"),
    (sample_system, "Reconfiguração S# (+ agrupa alterações no mesmo instante)"),
    (sample_removed, "Tarefa removida; instâncias restantes canceladas"),
]


# Legenda com um exemplo de cada elemento gráfico. Devolve o y onde a legenda termina.
def build_legend(shapes, legend_top):
    add_text(shapes, LEFT, legend_top, "Legenda", 13, "start")

    line_h = 26
    y = legend_top + 22
    sample_x = LEFT + 20     # centro do desenho de exemplo
    text_x = LEFT + 60       # início do texto

    for draw_sample, description in LEGEND_ITEMS:
        draw_sample(shapes, sample_x, y)
        add_text(shapes, text_x, y, description, 12)
        y += line_h

    add_text(shapes, LEFT, y, "Em faixas simultâneas, P#/I# identifica processador e instância.", 11)
    y += line_h
    return y


# Descrição dos eventos de reconfiguração (S1, S2...) no rodapé e marcadores no eixo.
# Devolve o y onde o texto termina.
def build_system_events(shapes, result, system_top, axis_y, width):
    add_text(shapes, LEFT, system_top,
             f"Configuração inicial: {result.initial_algorithm}, {result.initial_num_cpus} CPU(s)", 11)
    next_y = system_top + 20

    # tick -> números dos eventos S# que aconteceram nele
    markers = {}
    for index, event in enumerate(result.system_events, start=1):
        markers.setdefault(event.tick, []).append(index)
        description = f"S{index} | t={event.tick}: {event.description}"
        for line in textwrap.wrap(description, width=max(40, int((width - LEFT - RIGHT) / 6.2))):
            add_text(shapes, LEFT, next_y, line, 11)
            next_y += 17

    for tick, numbers in markers.items():
        add_diamond(shapes, tick_x(tick), axis_y + 35, COLOR_SYSTEM)
        label = f"S{numbers[0]}" + ('+' if len(numbers) > 1 else '')
        add_text(shapes, tick_x(tick), axis_y + 49, label, 9, 'middle', COLOR_SYSTEM)
    return next_y


# Função principal: devolve (lista_de_formas, largura, altura) do gráfico completo.
def build_gantt(result):
    shapes = []

    # A tarefa de menor ID fica mais perto do eixo X (embaixo); a de maior ID fica no topo.
    rows_by_id = build_rows(result)

    info_by_id = {info.id: info for info in result.tasks}

    # Posições verticais de cada bloco do gráfico
    axis_y = TOP + sum(row.height for row in rows_by_id.values())
    cpu_top = axis_y + 70
    system_top = cpu_top + result.max_cpus * CPU_ROW_H + 30
    width = max(MIN_WIDTH, tick_x(result.total_ticks) + RIGHT + 90)   # 90 = espaço de "tempo (ticks)"

    add_text(shapes, LEFT, 24,
             f"Gráfico de Gantt - algoritmo atual {result.algorithm} - {result.num_cpus} CPU(s) - {result.total_ticks} ticks",
             15, "start")

    build_row_backgrounds(shapes, result, rows_by_id)

    # linhas verticais da grade (desenhadas primeiro para ficarem atrás das barras)
    for tick in range(result.total_ticks + 1):
        add_line(shapes, tick_x(tick), TOP, tick_x(tick), axis_y, COLOR_GRID)

    build_task_rows(shapes, result, rows_by_id, info_by_id)
    build_suspended_rows(shapes, result, rows_by_id)
    build_axis(shapes, result, axis_y)
    build_events(shapes, result, rows_by_id)
    build_cpu_rows(shapes, result, cpu_top, info_by_id)
    next_y = build_system_events(shapes, result, system_top, axis_y, width)
    height = build_legend(shapes, next_y + 15) + 10

    # Reserva até um tamanho de fonte por caractere, com respiro dos dois lados do rótulo.
    longest_id = max((len(info.display_id) for info in result.tasks), default=0)
    extra_left = max(0, longest_id * TASK_LABEL_SIZE + 20 - LEFT)
    if extra_left:
        for shape in shapes:
            shape.x1 += extra_left
            shape.x2 += extra_left
            shape.points = [(x + extra_left, y) for x, y in shape.points]

    return shapes, width + extra_left, height
