# Reproducir los ensayos

[Análisis y conclusiones](../docs/ESCALABILIDAD.md) · [Serie RC3](results/scale.csv) · [Comparación RC2](results/resultados.csv)

## Escalabilidad de RC3

Desde la raíz del repositorio en Linux con Python 3.12. Los programas generan datos sintéticos en directorios temporales. No necesitan credenciales ni se conectan a servicios de entrega. Las mediciones de referencia se conservan en `benchmarks/results/`. Los comandos escriben en un directorio distinto.

```bash
set -eu
umask 077
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r benchmarks/engines/versions.txt .
work=$(mktemp -d)
echo "$work"
python benchmarks/scale.py --smoke
python benchmarks/scale.py > "$work/scale.jsonl"
python benchmarks/summarize.py "$work/scale.jsonl" > "$work/scale.csv"
python benchmarks/limit.py > "$work/limit.json"
python benchmarks/summarize.py benchmarks/results/scale.jsonl | cmp - benchmarks/results/scale.csv
```

El ensayo corto comprueba los tres perfiles y la sincronización de dos procesos. La ejecución completa crea un proceso nuevo por lote, comprueba los resultados y conserva las mediciones de las tres rondas. La última orden comprueba que la serie publicada permite regenerar el CSV, independientemente de los tiempos del equipo local.

En el CSV, `events` y `alerts` son cantidades por lote. `seconds`, `min_s` y `max_s` miden la ronda completa de detección. `events_s` suma el volumen de los procesos y lo divide por la mediana de la duración. Las fases y la relectura se expresan en segundos por lote. `rss_mib` es la mediana de los picos individuales y `peak_worker_mib` es el mayor pico individual. Los tamaños son medianas por lote en bytes. El JSONL conserva cada observación y la huella de las alertas.

## Comparación histórica de motores

Para consultar el informe interactivo, descarga [AegisLake-Rendimiento.html](results/AegisLake-Rendimiento.html) y ábrelo localmente. Sus cifras son las de la comparación previa, separadas de RC3. Los prototipos de C++ y DuckDB solo forman parte de esta comparación.

Para repetirla se necesita el historial de la rama de revisión, Git, Bash, GCC con C++17 y el entorno de Python anterior. Los tres árboles mantienen la misma versión de paquete para poder comparar las huellas de todos los archivos. El comando de compilación produce una biblioteca local en el directorio temporal. Usa solo la compilada por ti y ejecuta Python con sus comprobaciones habilitadas.

```bash
set -eu
set -o pipefail
umask 077
lab=$(mktemp -d)
echo "$lab"
mkdir "$lab/rc2" "$lab/pandas" "$lab/lazy"
git archive 057b128d4fd614b7512206364d47a3f31c312d3a src | tar -xf - -C "$lab/rc2"
git archive e2d40f8bd4123c89a378113ab5ff6b7bd7617161 src | tar -xf - -C "$lab/pandas"
git archive c5f620494f4302ba0e3e18c7bd15ac3184003128 src | tar -xf - -C "$lab/lazy"
cp benchmarks/engines/*.py benchmarks/engines/windows.cpp "$lab"
cd "$lab"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
export PYTHONPATH="$lab/rc2/src"
g++ -std=c++17 -O3 -Wall -Wextra -Werror -fPIC -shared windows.cpp -o windows.so
python parity.py
python run.py > all-perf.jsonl
python hot.py > hot.jsonl
python dashboard.py > dashboard-perf.jsonl
python cold.py rc2/src pandas/src lazy/src > cold.jsonl
python summary.py
```

`parity.py` compara las decisiones en 45 combinaciones de motor, semilla y umbral. `summary.py` comprueba las huellas de los 48 lotes y los nueve arranques antes de escribir `resultados.csv` y `cases.json`. La prueba del panel abre un puerto temporal local en 127.0.0.1. El informe HTML es una instantánea y no se regenera.

Los archivos `cli-perf.jsonl` y `direct.jsonl` documentan controles previos. El primero usó dos ejecutables separados mediante `cli_time.py`. El segundo ejecutó el detector instalado tras agrupar las reglas. En este control, la etiqueta interna `rc2` significa que el programa usó directamente la implementación instalada. Estos controles quedan fuera del cálculo principal.
