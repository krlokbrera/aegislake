# Escalabilidad de AegisLake 0.3.0rc3

25 de diciembre de 2026 · Motor de reglas de identidad · Linux, un nodo

**La primera inversión debería ser la ingesta.** Con 480.000 eventos y 4.000 alertas, el lote tardó 10,20 s y la ingesta 9,35 s. Las reglas ocuparon 0,33 s. Con más alertas, el primer límite puede ser el panel. A igualdad de 120.000 eventos, pasar de 1.000 a 20.000 alertas elevó el tiempo de 2,72 a 5,28 s y triplicó el almacenamiento.

[Repetir el análisis](../benchmarks/README.md) · [Resumen CSV](../benchmarks/results/scale.csv) · [Mediciones individuales](../benchmarks/results/scale.jsonl) · [Prueba del límite](../benchmarks/results/limit.json)

## Cuánto cabe en un lote

Medianas de tres ejecuciones por escenario con un proceso. El intervalo recoge el mínimo y el máximo observados. El pico RSS corresponde a todo el proceso hasta terminar la detección. La salida incluye la copia de entrada, Parquet, alertas, informes y exportaciones BI.

| Perfil | Eventos | Alertas | Mediana (s) | Intervalo (s) | Eventos/s | RSS (MiB) | Salida (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Baja incidencia | 12.000 | 100 | 0,34 | 0,28–0,41 | 34.944 | 151 | 2,6 |
| Baja incidencia | 60.000 | 500 | 1,37 | 1,36–1,74 | 43.906 | 240 | 12,8 |
| Baja incidencia | 120.000 | 1.000 | 2,72 | 2,49–2,75 | 44.146 | 324 | 25,6 |
| Baja incidencia | 240.000 | 2.000 | 5,12 | 4,80–6,22 | 46.864 | 503 | 51,1 |
| Baja incidencia | 480.000 | 4.000 | 10,20 | 9,39–14,52 | 47.059 | 880 | 103,0 |
| Alta incidencia | 12.000 | 2.000 | 0,52 | 0,49–0,55 | 23.273 | 156 | 8,4 |
| Alta incidencia | 60.000 | 10.000 | 2,36 | 2,21–2,47 | 25.413 | 245 | 41,9 |
| Alta incidencia | 120.000 | 20.000 | 5,28 | 4,90–5,42 | 22.718 | 324 | 83,7 |
| Denso | 120.000 | 1.000 | 2,54 | 2,25–3,24 | 47.307 | 324 | 25,1 |

En baja incidencia, multiplicar por ocho el volumen desde 60.000 eventos multiplicó el tiempo por 7,46 y el pico RSS por 3,67. El proceso mantiene en memoria las filas canónicas, el índice de duplicados y el DataFrame. Entre 120.000 y 480.000 eventos, cada 100.000 adicionales supusieron unos 154 MiB en promedio. El tamaño de campos y la cardinalidad pueden cambiar esa pendiente. **480.000 es el mayor lote ensayado**. Queda por medir el punto de agotamiento de memoria.

## Qué consume el tiempo

| Perfil y eventos | Ingesta (s) | Reglas (s) | Informes, panel y BI (s) | Relectura verificada (s) |
| --- | ---: | ---: | ---: | ---: |
| Baja · 120.000 | 2,447 | 0,151 | 0,069 | 0,030 |
| Alta · 120.000 | 2,641 | 0,355 | 1,836 | 0,267 |
| Denso · 120.000 | 2,315 | 0,080 | 0,066 | 0,031 |
| Baja · 480.000 | 9,350 | 0,326 | 0,241 | 0,147 |

Cada columna tiene su propia mediana. El tiempo total incluye además las huellas, la ordenación, la escritura de las alertas y la publicación local. La relectura se midió aparte. En el caso de alta incidencia, solo el cierre del lote ocupa cerca del 35 % del total. En el caso de baja incidencia con 480.000 eventos, incluso eliminar todo el coste mediano de las reglas ahorraría aproximadamente el 3 %.

### Límite del panel y riesgo de pérdida de contexto

El panel admite **20.000 alertas y 20 MiB de JSON**. Se deben cumplir ambas condiciones. El caso de 20.000 alertas generó 7,33 MiB de JSON y pasó. Con 120.006 eventos y 20.001 alertas, el detector rechazó la publicación, quedó un directorio temporal `.partial` y el catálogo mostró cero lotes. La prueba del límite de bytes usa un umbral reducido en los tests. Las razones largas pueden agotar los bytes antes que el número de alertas.

- Para un piloto con alta incidencia usaría 60.000 eventos como referencia inicial en este perfil. Sus 10.000 alertas dejan margen frente al límite por cantidad. Vigilaría por separado bytes, alertas, rechazos y lotes pendientes.
- Separar solo ventanas UTC completas de 15 minutos. Fraccionar por número de filas puede separar fallos del éxito posterior. Si una sola ventana rebasa el límite, aislar el lote y conservar el original. Habría que paginar la presentación o separar la generación del panel antes de ampliar ese caso.
- Comprobar la causa de cada fallo antes de reprocesar en una salida nueva. Evitar el reenvío del histórico. Véase la [guía operativa](OPERATIONS_ES.md).

## Cuánto aporta el paralelismo

Cada proceso trató un lote independiente de baja incidencia con 60.000 eventos y 500 alertas en un directorio propio. Se sincronizó el inicio. La duración abarca desde el primer inicio de detección hasta el último fin. Es una prueba de capacidad agregada con trabajo creciente.

| Procesos | Eventos totales por ronda | Duración (s) | Eventos/s agregados | Factor frente a uno | Eficiencia por proceso | Mayor RSS individual (MiB) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 60.000 | 1,37 | 43.906 | 1,00× | 100 % | 240,3 |
| 2 | 120.000 | 1,77 | 67.705 | 1,54× | 77 % | 240,3 |
| 4 | 240.000 | 1,90 | 126.558 | 2,88× | 72 % | 240,8 |

Cuatro procesos terminaron cuatro lotes en 1,90 s frente a unos 5,47 s si se encadenan cuatro medianas individuales. A cambio se necesitan varios espacios de memoria. Cuatro veces el mayor pico individual equivalen a unos 963 MiB para prever capacidad antes del margen del sistema. El consumo simultáneo total queda sin medir.

`watch` procesa los archivos en serie. La prueba usa procesos independientes del banco de pruebas, cada uno con sus propios datos y salidas. Ejecutar varias copias sobre la misma bandeja introduciría competencia por directorios y recibos. Para aprovechar el resultado, asignaría lotes disjuntos a trabajadores con propiedad exclusiva y comprobaría la recuperación ante caída antes de habilitar envíos.

## Prioridades de ingeniería

1. **Reducir el coste de lectura.** Medir por separado la validación JSON, las huellas, la deduplicación, la ordenación y Parquet en [lake.py](../src/aegislake/lake.py). Probar lectura por bloques con un índice de duplicados compartido por lote y estado por ventana. Exigir las mismas alertas y los mismos recuentos de aceptados, duplicados y rechazados con entradas desordenadas.
2. **Acotar el trabajo del panel.** La [prueba HTTP anterior](../benchmarks/results/dashboard-perf.jsonl) registró 84 ms con un lote, 651 ms con diez y 1.767 ms con treinta para listar y abrir un detalle de 2.000 alertas. Eran copias con enlaces duros en caché, sin renderizado. El [servidor](../src/aegislake/dashboard_server.py) recorre y verifica el catálogo en ambas peticiones. Evaluar un índice de metadatos con invalidación, preservando la verificación del contenido seleccionado y las pruebas de manipulación.
3. **Probar carga sostenida.** Medir p50, p95, edad de la cola, memoria conjunta, espacio temporal y latencia de entrega bajo un ritmo real de llegadas. Separar carga en frío, reintentos y respuesta humana. Los resultados actuales permiten elegir qué medir primero. Tres observaciones por caso son insuficientes para comprometer un SLA.

## Método y alcance

- 11 escenarios, tres rondas rotando el orden, 45 lotes y 4.752.000 eventos sintéticos, excluidos relecturas y el ensayo de rechazo. Cada lote cubre una ventana UTC. Baja y alta incidencia usan seis eventos por identidad, con alerta en una de cada veinte identidades o en todas, respectivamente. El perfil denso usa 120 eventos por identidad y todas generan alerta.
- Cada proceso nuevo ejecuta `operations.detect(..., demo=True)`. Se excluyen arranque, generación de entrada, verificación posterior, red y entrega. Se comprueban huellas, recuentos de eventos y críticas, catálogo e idempotencia. La tasa divide los eventos de la ronda entre la mediana de tiempo de pared.
- Linux x86-64 compartido, AMD EPYC 9V74, nueve CPU disponibles, 9,7 GiB de RAM, Python 3.12.16, pandas 3.1.2, NumPy 2.5.5 y PyArrow 26.0.1. OpenBLAS, MKL y OpenMP limitados a un hilo. La carga de la máquina y la caché pueden variar. El estudio se limita al motor local de reglas. Quedan fuera el entrenamiento ML, el rendimiento distribuido, las fuentes reales y la eficacia de las alertas.
- La [comparación previa de motores](../benchmarks/results/AegisLake-Rendimiento.html) midió la base RC2 frente a pandas, DuckDB y C++17. En 12.000 eventos y 2.000 alertas, el tiempo mediano del comando completo pasó de 5,50 a 1,12 s con agrupación y carga diferida. Es una serie independiente que incluye el arranque. RC3 incorpora ambos cambios en Python. Los prototipos siguen aislados del producto.
