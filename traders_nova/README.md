# Traders Nova

`catalogo.json` es la fuente de las reseñas y estrategias. Para publicar una estrategia:

1. Copia el archivo a `traders_nova/archivos/` (solo el nombre, sin carpetas).
2. Agrega en `estrategias` del trader:
   `{"id": "eladio-ema-h1", "titulo": "…", "descripcion": "…", "archivo": "eladio-ema-h1.ex5"}`
3. `resena` es el texto que ve el alumno (párrafos separados por línea en blanco).

Los archivos nunca se sirven por ruta estática: solo `GET /api/v1/traders-nova/descargar?id=…`
y solo a alumnos con membresía de paga.
