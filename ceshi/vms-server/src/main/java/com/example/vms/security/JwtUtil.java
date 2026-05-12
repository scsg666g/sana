package com.example.vms.security;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import jakarta.annotation.PostConstruct;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.crypto.SecretKey;
import java.nio.charset.StandardCharsets;
import java.util.Date;
import java.util.HashMap;
import java.util.Map;

@Component
public class JwtUtil {
    @Value("${vms.jwt.secret}")
    private String secret;
    @Value("${vms.jwt.access-expire-seconds:7200}")
    private long accessExpire;
    @Value("${vms.jwt.refresh-expire-seconds:604800}")
    private long refreshExpire;
    @Value("${vms.jwt.issuer:vms}")
    private String issuer;

    private SecretKey key;

    @PostConstruct
    public void init() {
        byte[] bytes = secret.getBytes(StandardCharsets.UTF_8);
        if (bytes.length < 32) {
            throw new IllegalStateException("vms.jwt.secret must be >= 32 bytes");
        }
        this.key = Keys.hmacShaKeyFor(bytes);
    }

    public String generateAccess(Long userId, String username) {
        return build(userId, username, accessExpire, "access");
    }

    public String generateRefresh(Long userId, String username) {
        return build(userId, username, refreshExpire, "refresh");
    }

    private String build(Long userId, String username, long ttlSeconds, String type) {
        Date now = new Date();
        Map<String, Object> claims = new HashMap<>();
        claims.put("uid", userId);
        claims.put("type", type);
        return Jwts.builder()
                .issuer(issuer)
                .subject(username)
                .claims(claims)
                .issuedAt(now)
                .expiration(new Date(now.getTime() + ttlSeconds * 1000L))
                .signWith(key)
                .compact();
    }

    public Claims parse(String token) {
        return Jwts.parser().verifyWith(key).build().parseSignedClaims(token).getPayload();
    }

    public long getAccessExpire() { return accessExpire; }
}