FROM eclipse-temurin:17-jdk-alpine AS build
WORKDIR /app
COPY pom.xml ./
RUN apk add --no-cache maven && mvn -q -B -e -DskipTests dependency:go-offline || true
COPY src ./src
RUN mvn -q -B -e -DskipTests package

FROM eclipse-temurin:17-jre-alpine
WORKDIR /app
ENV TZ=Asia/Shanghai
COPY --from=build /app/target/vms-server-1.0.0.jar app.jar
EXPOSE 8080
ENTRYPOINT ["java","-jar","/app/app.jar"]