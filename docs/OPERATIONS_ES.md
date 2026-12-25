# AegisLake 0.3.0rc3 · De los eventos a la revisión humana

Esta candidata con licencia MIT procesa lotes locales de autenticación. Permite probar el flujo sin cuenta de nube, permisos nuevos ni destinos de pago. La interfaz está en inglés. El piloto requiere validar los conectores con los receptores elegidos y calibrar las reglas sobre datos autorizados.

## Probar el recorrido sin enviar datos

Desde la raíz del código fuente, con Python 3.11 o 3.12 en un entorno virtual activo, ejecuta

```bash
python -m pip install .
aegislake watch --once --demo --inbox examples/operations --output runs
aegislake serve --runs runs --port 8767
```

1. Abre [el panel local](http://127.0.0.1:8767/dashboard.html). Comprueba que indica datos sintéticos. Los 111 eventos generan 24 ventanas con alerta, 3 críticas, 9 altas y 12 medias.
2. Pulsa **Critical**, despliega la primera alerta y comprueba la regla, la hora UTC, el identificador y el motivo. Anota el lote y el identificador si vas a registrar una decisión.
3. Pulsa **Clear filters** y abre **MITRE ATT&CK**. La hipótesis T1078 enlaza con 12 ventanas. Un mapeo describe una hipótesis de investigación. La confirmación requiere evidencia adicional.
4. Abre los tres formatos de `runs/ops-*/bi/`. Una segunda ejecución de la misma orden de lectura de carpeta debe omitir el lote ya procesado.
5. Para procesar un único fichero, usa `aegislake detect --demo --input examples/operations/sample.jsonl --output runs`. El modo demo impide enviar alertas. Los identificadores `sample-` se reservan para la muestra.

El HTML estático conserva la captura inicial. El servidor escucha en 127.0.0.1 y muestra decisiones y recibos al actualizar. Evita compartir el puerto, los HTML o el JSON exportado por el panel. El JSON de investigación puede incluir seudónimos y motivos. Para BI usa exclusivamente la proyección `bi/`.

## Preparar entradas

Usa un directorio de entrada y otro de resultados por organización y fuente, accesibles solo al operador. Ejecuta un solo proceso escritor. Escribe un fichero temporal y renómbralo de forma atómica dentro de la bandeja al terminar. Mantén su contenido inmutable. Se omiten entradas ocultas, enlaces simbólicos y extensiones ajenas al formato.

| Formato de entrada | Estructura requerida |
| --- | --- |
| `canonical` | JSONL o NDJSON de [eventos canónicos](../schemas/auth-event.schema.json) ya seudonimizados, con identificador estable, zona horaria, éxito booleano, MFA booleano o nulo y país. Omite las etiquetas |
| `wazuh` | JSONL o NDJSON de alertas SSH con decodificador sshd, agente, hora y mensaje compatible. Consulta `adapted.jsonl.quality.json` para descartes del adaptador |
| `entra` | Un archivo JSON con una lista de inicios de sesión de Graph o su envoltorio `value`. Reúne las páginas antes de procesar. Se usa `status.errorCode` |
| `splunk` | Un resultado JSON por línea, directo o en `result`, con `event_id`, `_time` en ISO 8601 con zona, `user`, `src`, `dest` y `action` igual a `success` o `failure` |

Para Splunk, asigna los nombres de tu búsqueda guardada antes de exportar. Necesitas un ID de evento original estable. Evita realimentar al detector con los eventos `aegislake:alert` que genera su propia salida. Los adaptadores leen archivos exportados. La obtención periódica desde cada proveedor corresponde al colector autorizado.

Para los tres adaptadores externos inyecta `AEGIS_PSEUDONYM_KEY` mediante el gestor de secretos del proceso, con al menos 32 bytes aleatorios. Mantén la clave estable durante el periodo de correlación. Para rotarla separa el nuevo espacio de identidades y valida la transición. El formato canónico conserva los identificadores recibidos. Revisa la procedencia antes de aceptar datos.

```bash
aegislake watch --inbox inbox --format wazuh --output runs --interval 60
```

El intervalo predeterminado es 60 segundos, con mínimo de 10. Cada fichero debe contener ventanas UTC completas de 15 minutos, alineadas a los minutos 00, 15, 30 y 45. El colector debe esperar a que cierre la ventana y contemplar el retraso de la fuente. No hay correlación entre archivos. Si llegan datos tardíos, reconstruye la ventana en otra raíz sin envíos y revisa las diferencias antes de distribuir correcciones. La latencia incluye cierre de ventana, exportación, espera y entrega.

## Decidir qué se escala

Se conserva la prioridad más alta por identidad y ventana. El umbral inicial de cinco fallos es una decisión configurable para el piloto mediante `--min-failures` en `detect` y `watch`. El mínimo permitido es dos.

| Prioridad | Regla | Condición | Destino si se habilita |
| --- | --- | --- | --- |
| Crítica | AUTH-01 | Cinco o más fallos y un éxito estrictamente posterior con igual usuario, origen y destino | SIEM y operador |
| Alta | AUTH-02 | Cinco o más fallos de la misma combinación sin cumplir AUTH-01 | SIEM |
| Media | AUTH-03 | Actividad en cuatro destinos distintos o más | SIEM |
| Revisión | MODEL | Ventana seleccionada únicamente por el modelo de `score` | SIEM |

Los valores de ordenación de las reglas son 1, 0,75 y 0,5. En `score` se conserva la puntuación del modelo si coincide con una regla. Decide el escalado por `severity`. La puntuación carece de calibración probabilística. Las reglas operan sobre todas las ventanas y pueden superar el cupo del modelo. `run` y `demo` mantienen la evaluación etiquetada aparte. Para usar `score` reproductiblemente se exige una referencia de la misma versión y dependencias. Las referencias sintéticas bloquean el envío.

Empieza sin envíos y revisa recuperaciones legítimas de contraseña, NAT, servicios compartidos y cuentas administrativas. Separa el periodo de ajuste del periodo posterior de evaluación. Mide avisos por turno, cobertura de los eventos válidos, proporción revisada, falsos positivos adjudicados y retraso hasta la intervención. La muestra sirve para probar el software. La eficacia real queda pendiente de medición.

## Destinos opcionales

Revisa [las variables disponibles](../.env.example). La aplicación lee el entorno y no carga ficheros de configuración de forma automática. Guarda las URL de webhook como secretos. Usa solo destinos HTTPS aprobados y credenciales limitadas a ingesta. Los destinos externos pueden facturar por volumen.

| Selección | Variables | Contrato |
| --- | --- | --- |
| `splunk` | `AEGIS_SPLUNK_URL`, `AEGIS_SPLUNK_TOKEN` | [Splunk HEC](https://help.splunk.com/en/splunk-enterprise/get-data-in/collect-http-event-data/set-up-and-use-http-event-collector-in-splunk-web) con ruta completa `/services/collector/event`, autenticación Splunk y sourcetype `aegislake:alert`. Requiere código 0, sin indexer acknowledgement |
| `elastic` | `AEGIS_ELASTIC_URL`, `AEGIS_ELASTIC_TOKEN` | [Elasticsearch](https://www.elastic.co/docs/api/elasticsearch/operation/operation-index) con URL del índice existente y clave API codificada. PUT a `/_doc/<id>` con `@timestamp`. Usa un índice normal y deshabilita la creación automática |
| `sentinel` | `AEGIS_SENTINEL_URL`, `AEGIS_SENTINEL_TOKEN` | [Azure Monitor Logs Ingestion](https://learn.microsoft.com/en-us/azure/azure-monitor/logs/logs-ingestion-api-overview) hacia un flujo DCR existente con ruta completa y `api-version`. El esquema debe aceptar las columnas BI y `TimeGenerated`. La renovación del token Bearer es externa. Reinicia el proceso con el token actualizado |
| `operator` | `AEGIS_OPERATOR_URL`, `AEGIS_OPERATOR_TOKEN` | POST JSON con Bearer a una ruta interna. Incluye la fila BI, `text` y `action=human_review`. El receptor puede integrarse con la guardia o el gestor de incidentes |
| `slack` | `AEGIS_SLACK_URL` | [Webhook entrante](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/) en hooks.slack.com o hooks.slack-gov.com. Envía texto con regla, hora, lote e ID a un canal privado. Espera respuesta `ok` |

Los tokens se inyectan sin el prefijo de autorización. Antes de activar la entrega confirma el receptor en un entorno de prueba autorizado. Los comandos siguientes **sí envían** si los destinos están configurados. La primera orden procesa también el histórico disponible en la bandeja. Empieza con una bandeja vacía.

```bash
aegislake watch --inbox inbox --format splunk --output runs --send splunk operator
aegislake dispatch --run runs/LOTE --send elastic sentinel slack
```

Los avisos al operador y Slack se limitan a críticas sin decisión de falso positivo. El envío al SIEM cubre todas las prioridades. En Sentinel la ingesta deja los registros disponibles para reglas analíticas configuradas por el administrador. AegisLake no crea incidentes nativos, recursos de nube ni permisos.

## Revisar y recuperar

Busca el ID recibido en el lote correspondiente. Confirma la sesión con el propietario, contrasta el dispositivo y registra una decisión con alias.

```bash
aegislake review --run runs/LOTE --alert-id ID --reviewer turno-a --decision needs_context
```

Puedes elegir entre `needs_context`, `true_positive` o `false_positive`. La última decisión se refleja en BI y en el panel local. Los envíos aceptados conservan su contenido original. La aplicación no revoca sesiones ni bloquea cuentas. El filtro **Critical · check delivery** muestra críticas sin recibo satisfactorio en ese lote, incluidas las que operan sin destino. La recepción técnica y la atención humana son pasos independientes.

- Se priorizan los canales humanos. Cada solicitud tiene un tiempo de espera de 8 segundos por operación de red. Ante errores de transporte, 429 o 5xx se realizan hasta tres intentos con pausas de uno y dos segundos. Se rechazan redirecciones.
- Conserva `delivery.sqlite`, `reviews.sqlite` y `.processed/`. El registro de entregas distingue destino, URL, alerta, regla y gravedad. Un cambio de URL puede repetir envíos. El receptor debe deduplicar por `Idempotency-Key` cuando sea posible. Una respuesta perdida puede causar duplicados.
- Supervisa la salida JSON, en especial `failed_batches`, `failed`, `invalid_targets` y `quality.rejected`. Las órdenes puntuales devuelven un código distinto de cero ante fallos de entrega. El proceso continuo vuelve a intentar lotes pendientes en el siguiente barrido. Asegura una alarma independiente para caídas del proceso o falta de datos.
- Una carpeta `.partial` queda fuera del catálogo. Presérvala y diagnostica la entrada antes de reintentar en un espacio limpio sin envíos. El comando `dispatch` sin `--send` regenera BI de un lote completo. Las huellas detectan alteraciones accidentales y requieren un directorio de confianza.
- Archiva las entradas procesadas mediante la política privada del operador. El servicio no borra archivos. Usa almacenamiento cifrado, permisos restrictivos y copias protegidas. El procesamiento es local y en memoria. Cada panel admite hasta 20 000 alertas y 20 MiB de JSON.

## Actualizar desde RC1 o RC2

RC3 agrupa los cálculos de las reglas y aplaza las importaciones de entrenamiento. La versión interviene en la identidad del lote. Un fichero de RC2 puede generar otro identificador en RC3. Mantén separados los recibos y evita reenviar el histórico. Consulta el [análisis de escalabilidad](ESCALABILIDAD.md) antes de aumentar la carga.

Conserva la instalación anterior y sus archivos privados. Usa una bandeja vacía y una raíz separada para la nueva versión. No vuelvas a colocar los lotes históricos en una bandeja con envíos habilitados. Desde RC2, el lector verifica las huellas de los informes y la procedencia de la referencia. Los lotes de RC1 carecen de estas comprobaciones y requieren su lector original. No edites sus marcadores. Las referencias de evaluación para `score` deben coincidir en versión y dependencias.

Si se interrumpe una entrega, el panel muestra `partial` cuando alguno de los canales de operador aceptó el mensaje y otro sigue sin confirmar. `failed` indica que ningún canal solicitado consta como aceptado. Revisa los destinos y reintenta con `dispatch`. Un envío sin respuesta puede haber llegado al receptor. Comprueba el identificador de alerta antes de escalar otra vez.

Si falta un lote ya registrado, cambió su contenido verificado o su recibo está incompleto, `watch` registra un fallo y evita repetir la entrega. Restaura la copia privada correcta. Las huellas cubren los informes, el panel y la cola operativa. Los archivos BI son derivados regenerables y los registros SQLite son mutables. El directorio, los marcadores y el proceso escritor deben ser de confianza.

## Conectar BI

El [contrato v1](../schemas/alert.schema.json) define una fila por alerta. Importa **un solo formato** por lote desde `bi/alerts.csv`, `bi/alerts.parquet` o `bi/alerts.ndjson`. Los diez campos incluyen identificadores correlacionables. Conserva también esta proyección en privado.

- En Power BI o Tableau importa el CSV UTF-8 con cabecera y separador coma o usa el conector Parquet disponible. Mantén los identificadores y la versión como texto, interpreta `window_utc` con zona y `score` como decimal. En `techniques` el separador es `|`.
- Para un BI con SQL utiliza [la consulta DuckDB](../sql/operations_bi.sql) sobre una raíz de lotes completos y sin solapamientos. Excluye demostraciones y carpetas parciales. Para probar con la muestra cambia el filtro a `AND synthetic_reference` en una copia de la consulta.
- Para otras herramientas usa la importación NDJSON o transforma las filas en el almacén autorizado. Actualiza por `run_id` y `alert_id` al cambiar una decisión. No sumes replays del mismo periodo. Un informe útil muestra críticas pendientes, distribución por regla y evolución diaria. La lógica de aviso funciona aunque el BI esté desconectado.
