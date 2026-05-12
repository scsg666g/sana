package com.example.vms.module.auth;

import com.example.vms.common.exception.BizException;
import com.example.vms.common.response.R;
import com.example.vms.module.user.SysUser;
import com.example.vms.module.user.SysUserService;
import com.example.vms.security.JwtUtil;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.validation.Valid;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.web.bind.annotation.*;

import java.util.Collections;
import java.util.concurrent.TimeUnit;

@Tag(name = "鉴权")
@RestController
@RequestMapping("/api/v1/auth")
public class AuthController {
    private final SysUserService userService;
    private final PasswordEncoder passwordEncoder;
    private final JwtUtil jwtUtil;
    private final StringRedisTemplate redis;

    public AuthController(SysUserService userService, PasswordEncoder passwordEncoder,
                          JwtUtil jwtUtil, StringRedisTemplate redis) {
        this.userService = userService;
        this.passwordEncoder = passwordEncoder;
        this.jwtUtil = jwtUtil;
        this.redis = redis;
    }

    @Operation(summary = "登录")
    @PostMapping("/login")
    public R<LoginResponse> login(@Valid @RequestBody LoginRequest req) {
        SysUser u = userService.findByUsername(req.getUsername());
        if (u == null || u.getDeleted() != null && u.getDeleted() == 1) {
            throw new BizException(400, "账号或密码错误");
        }
        if (u.getStatus() != null && u.getStatus() == 0) {
            throw new BizException(403, "账号已停用");
        }
        if (!passwordEncoder.matches(req.getPassword(), u.getPassword())) {
            throw new BizException(400, "账号或密码错误");
        }
        String access = jwtUtil.generateAccess(u.getId(), u.getUsername());
        String refresh = jwtUtil.generateRefresh(u.getId(), u.getUsername());

        LoginResponse resp = new LoginResponse();
        resp.setToken(access);
        resp.setRefreshToken(refresh);
        resp.setExpiresIn(jwtUtil.getAccessExpire());
        LoginResponse.UserInfo ui = new LoginResponse.UserInfo();
        ui.setId(u.getId());
        ui.setUsername(u.getUsername());
        ui.setRealName(u.getRealName());
        ui.setRoles(Collections.singletonList("ADMIN"));
        ui.setPermissions(Collections.singletonList("*:*:*"));
        resp.setUserInfo(ui);
        return R.ok(resp);
    }

    @Operation(summary = "登出")
    @PostMapping("/logout")
    public R<?> logout(@RequestHeader(value = "Authorization", required = false) String auth) {
        if (auth != null && auth.startsWith("Bearer ")) {
            String token = auth.substring(7);
            redis.opsForValue().set("jwt:blacklist:" + token, "1", jwtUtil.getAccessExpire(), TimeUnit.SECONDS);
        }
        return R.ok();
    }
}