package com.example.vms.module.user;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.util.StringUtils;

@Service
public class SysUserService {
    private final SysUserMapper mapper;
    private final PasswordEncoder passwordEncoder;

    public SysUserService(SysUserMapper mapper, PasswordEncoder passwordEncoder) {
        this.mapper = mapper;
        this.passwordEncoder = passwordEncoder;
    }

    public SysUser findByUsername(String username) {
        return mapper.selectOne(new LambdaQueryWrapper<SysUser>().eq(SysUser::getUsername, username));
    }

    public IPage<SysUser> page(long current, long size, String keyword) {
        LambdaQueryWrapper<SysUser> w = new LambdaQueryWrapper<>();
        if (StringUtils.hasText(keyword)) {
            w.like(SysUser::getUsername, keyword).or().like(SysUser::getRealName, keyword);
        }
        w.orderByDesc(SysUser::getId);
        return mapper.selectPage(new Page<>(current, size), w);
    }

    public Long create(SysUser u) {
        u.setPassword(passwordEncoder.encode(u.getPassword() == null ? "123456" : u.getPassword()));
        mapper.insert(u);
        return u.getId();
    }

    public boolean update(SysUser u) {
        if (StringUtils.hasText(u.getPassword())) {
            u.setPassword(passwordEncoder.encode(u.getPassword()));
        } else {
            u.setPassword(null);
        }
        return mapper.updateById(u) > 0;
    }

    public boolean delete(Long id) { return mapper.deleteById(id) > 0; }

    public SysUser get(Long id) { return mapper.selectById(id); }
}