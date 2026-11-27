# AgroGest - Comandos de build antes de hacer push

Antes de cada `git push`, ejecutar en orden:

## 1. Compilar SCSS
```bash
npx sass scss/custom-bootstrap.scss static/css/custom-bootstrap.min.css --style=compressed
```

## 2. Recopilar estáticos
```bash
python3 manage.py collectstatic --noinput
```

## 3. Commitear los assets generados
```bash
git add staticfiles static/css/custom-bootstrap.min.css
git commit -m "build assets"
git push
```

---

> Las migraciones se aplican solas al llegar a `main`, con el workflow `.github/workflows/production-migrations.yml`. No hace falta lanzarlas a mano.

## Dependencias en local
```bash
pip install -r requirements-dev.txt   # producción + debug-toolbar + tests
```
`requirements.txt` es solo lo que se instala en producción (Vercel).