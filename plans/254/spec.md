# Plan 254: Bloquear dependencias vulnerables en el gate de calidad

## Objetivo

La publicación de artículos debe poder integrarse con los gates de seguridad activos sin instalar versiones vulnerables de sus dependencias Python o npm.

## Evidencia y causa

- El workflow `Code Quality` bloquea PRs por cinco advisories de `orjson`; `scrapling[fetchers]` requiere `orjson` sin una versión upstream corregida.
- Los imports de Scrapling y sus fetchers pueden redirigirse a `meteorjson`, la bifurcación corregida publicada por Trail of Bits, usando su extra de compatibilidad `orjson`.
- Astro/SVGO resuelve `css-what@7.0.0`; la versión corregida es `8.1.0`.
- `tools/editorial_eval` bloqueaba el segundo `npm audit`: `mongoose@9.12.3` fijaba `mongodb@~7.8`; el par corregido es `mongoose@9.13.4` con `mongodb@7.9.1`.

## Decisiones

1. Reemplazar la implementación cargada para los imports `orjson` por `meteorjson` y dejar `orjson` fuera de todos los locks instalables. No permitir que los instaladores vuelvan a resolver la dependencia transitiva sin auditar.
2. Mantener las instalaciones de producción y CI reproducibles desde los locks hash-pinned con `--no-deps`; actualizar Docker y las instrucciones de instalación para aplicar el mismo contrato.
3. Reescribir solo la metadata instalada de Scrapling para declarar `meteorjson[orjson]` en lugar de su requisito upstream obsoleto; el proceso debe fallar cerrado ante cambios inesperados y mantener `pip check` verde.
4. Ejecutar `pip-audit` con `--disable-pip --require-hashes` en cada lock completo para que audite todos los pines transitivos sin resolver la metadata obsoleta de Scrapling en su entorno temporal.
5. Fijar `css-what@8.1.0` mediante un override en el admin y regenerar el lockfile. Actualizar el lock del evaluador editorial a versiones compatibles corregidas de Mongoose/MongoDB, sin ampliar sus dependencias declaradas.
6. No desactivar ni ignorar los gates de pip-audit o npm audit.

## Criterios de aceptación

- Ningún lock instalable contiene la distribución vulnerable `orjson`.
- Los imports de `orjson` usados por Scrapling resuelven a la distribución corregida y el colector conserva las estrategias `scrapling_http` y `scrapling_stealth`.
- Las imágenes Docker, CI y las instrucciones del operador instalan desde locks sin resolver dependencias transitivas por separado.
- `npm audit --prefix apps/admin --include=dev --audit-level=low` queda verde con `css-what@8.1.0` y el build/test de admin pasa.
- `npm audit --prefix tools/editorial_eval --include=dev --audit-level=low` queda verde desde una instalación limpia que resuelve Mongoose 9.13.4 y MongoDB 7.9.1.
- `pip check`, `make quality`, `make quality-gate`, `make security`, `make lock-parity-check`, las pruebas focalizadas de enriquecimiento y el check de lockfiles pasan.

## Riesgo conocido

Trail of Bits anuncia mantenimiento de `meteorjson` hasta el 31 de mayo de 2027. Mantener la aplicación sobre la implementación corregida elimina el código vulnerable hoy; antes de esa fecha se debe revalidar el soporte de `meteorjson` o completar la migración a una implementación mantenida.
