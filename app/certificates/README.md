# CA pública de Amazon RDS — us-east-2

Contrato D-23, Task032. No contiene claves privadas ni credenciales.

- Origen oficial: [bundle regional de AWS](https://truststore.pki.rds.amazonaws.com/us-east-2/us-east-2-bundle.pem).
- Procedencia local: copia byte a byte del bundle ya verificado y versionado en
  `personal-blog-infra/terraform/modulos/ejecutor_privado/codigo_h0316/rds-ca-us-east-2.pem`
  (Task031; base de infra `435cef7`). No se descarga durante build ni arranque.
- SHA-256: `d46e1bdfda05c8e7644e50930806a19b139a222542bf0348082fb59ece2b5fa5`.
- Contiene tres raíces públicas regionales (RSA2048 G1, RSA4096 G1, ECC384 G1),
  sin certificados intermedios. Los tests comprueban región, cantidad y subject = issuer.
- Ruta productiva en el ZIP: `/var/task/app/certificates/rds-us-east-2-bundle.pem`.
  El DSN debe exigir `sslmode=verify-full` y `sslrootcert` apuntando a esa ruta.
  Incluir el archivo por sí solo no activa TLS ni prueba una conexión con RDS.
- Una actualización requiere revisar procedencia/certificados, actualizar el pin y
  repetir build reproducible y negativos. No se acepta automáticamente un bundle nuevo.

El empaquetador comprueba el pin tanto en el árbol construido como leyendo el ZIP.
Recalcular el checksum externo del ZIP no permite sustituir la CA. Se mantiene el
rechazo de todo PEM fuera de las rutas exactas autorizadas y de material de clave.
La validación de CA y hostname contra PostgreSQL corresponde al ensayo TLS real de Task032.
