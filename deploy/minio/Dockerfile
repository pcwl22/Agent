# MinIO Community distributes source only. Build the unmodified official source
# at an immutable commit; include its license in the runtime image.
FROM golang@sha256:3b4a11519ad929d1e1d261a12cff056f0c85b735253d7d861346b9c6f8b36437 AS build
ENV CGO_ENABLED=0
RUN GOBIN=/out go install github.com/minio/minio@7aac2a2c5b7c882e68c1ce017d8256be2feea27f

FROM python@sha256:c3d81d25b3154142b0b42eb1e61300024426268edeb5b5a26dd7ddf64d9daf28
COPY --from=build /out/minio /usr/local/bin/minio
COPY --from=build /go/pkg/mod/github.com/minio/minio@*/LICENSE /usr/share/licenses/minio/LICENSE
RUN mkdir /minio_data && chown 10001:10001 /minio_data
USER 10001:10001
EXPOSE 9000
ENTRYPOINT ["minio"]
CMD ["server", "/minio_data"]
