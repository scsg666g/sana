package com.example.vms.module.auth;

import lombok.Data;
import java.util.List;

@Data
public class LoginResponse {
    private String token;
    private String refreshToken;
    private long expiresIn;
    private UserInfo userInfo;

    @Data
    public static class UserInfo {
        private Long id;
        private String username;
        private String realName;
        private List<String> roles;
        private List<String> permissions;
    }
}